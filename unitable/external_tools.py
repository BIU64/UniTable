"""External Software Tools Gateway & WeChat (OpenClaw Official iLink Channel) Engine (`S15-v0.1`)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import pathlib
import random
import re
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable

from .db import UniTableDB, now_iso
from .external_web_tools import ExternalWebToolsEngine
from .policy import is_within_allowed_roots

DEFAULT_WECHAT_ILINK_BASE = "https://ilinkai.weixin.qq.com"
DEFAULT_WECHAT_CDN_BASE = "https://novac2c.cdn.weixin.qq.com/c2c"
WECHAT_CONNECTOR_ID = "wechat_openclaw"
WECHAT_CHANNEL_VERSION = "1.0.2"
_ALLOWED_WECHAT_HOSTS = ("ilinkai.weixin.qq.com",)
MAX_WECHAT_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MiB safe ceiling for WeChat media uploads
_WECHAT_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"})
_FORBIDDEN_WECHAT_FILE_PARTS = frozenset({".unitable", "blind_drafts", "runtime_scopes", ".git"})
_FORBIDDEN_WECHAT_FILENAMES = frozenset({"external_secrets.json", ".env", ".env.local"})


def _is_loopback_url(url: str) -> bool:
    parsed = urllib.parse.urlsplit((url or "").strip())
    return (parsed.hostname or "").lower() in ("127.0.0.1", "localhost", "::1")


def is_allowed_wechat_cdn_url(url: str) -> bool:
    """Allow only official Tencent WeChat CDN hosts (`*.weixin.qq.com`) or loopback for local testing."""
    raw = (url or "").strip()
    if not raw:
        return False
    parsed = urllib.parse.urlsplit(raw)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    if scheme == "https" and (host == "weixin.qq.com" or host.endswith(".weixin.qq.com")):
        return True
    if scheme in ("http", "https") and host in ("127.0.0.1", "localhost", "::1"):
        return True
    return False


# -------------------- Pure-Python Stdlib AES-128-ECB + PKCS#7 (Zero External Deps) --------------------
_AES_SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)
_AES_INV_SBOX = tuple(_AES_SBOX.index(i) for i in range(256))
_AES_RCON = (0x01000000, 0x02000000, 0x04000000, 0x08000000, 0x10000000, 0x20000000, 0x40000000, 0x80000000, 0x1B000000, 0x36000000)


def _gf_mul(a: int, b: int) -> int:
    res = 0
    for _ in range(8):
        if b & 1:
            res ^= a
        hi = a & 0x80
        a = (a << 1) & 0xFF
        if hi:
            a ^= 0x1B
        b >>= 1
    return res


def _build_aes_tables() -> tuple[
    tuple[int, ...], tuple[int, ...], tuple[int, ...], tuple[int, ...],
    tuple[int, ...], tuple[int, ...], tuple[int, ...], tuple[int, ...],
]:
    te0, te1, te2, te3 = [], [], [], []
    td0, td1, td2, td3 = [], [], [], []
    for i in range(256):
        s = _AES_SBOX[i]
        s2 = _gf_mul(s, 2)
        s3 = s2 ^ s
        w = (s2 << 24) | (s << 16) | (s << 8) | s3
        te0.append(w)
        te1.append(((w >> 8) | (w << 24)) & 0xFFFFFFFF)
        te2.append(((w >> 16) | (w << 16)) & 0xFFFFFFFF)
        te3.append(((w >> 24) | (w << 8)) & 0xFFFFFFFF)

        inv = _AES_INV_SBOX[i]
        dw = (_gf_mul(inv, 14) << 24) | (_gf_mul(inv, 9) << 16) | (_gf_mul(inv, 13) << 8) | _gf_mul(inv, 11)
        td0.append(dw)
        td1.append(((dw >> 8) | (dw << 24)) & 0xFFFFFFFF)
        td2.append(((dw >> 16) | (dw << 16)) & 0xFFFFFFFF)
        td3.append(((dw >> 24) | (dw << 8)) & 0xFFFFFFFF)
    return (
        tuple(te0), tuple(te1), tuple(te2), tuple(te3),
        tuple(td0), tuple(td1), tuple(td2), tuple(td3),
    )


_TE0, _TE1, _TE2, _TE3, _TD0, _TD1, _TD2, _TD3 = _build_aes_tables()


def _aes128_expand_key(key: bytes) -> list[int]:
    if len(key) != 16:
        raise ValueError("AES-128 密钥长度必须为 16 字节")
    w = list(struct.unpack(">4I", key))
    sbox = _AES_SBOX
    for i in range(4, 44):
        temp = w[i - 1]
        if i % 4 == 0:
            temp = (
                (sbox[(temp >> 16) & 0xFF] << 24)
                | (sbox[(temp >> 8) & 0xFF] << 16)
                | (sbox[temp & 0xFF] << 8)
                | sbox[(temp >> 24) & 0xFF]
            ) ^ _AES_RCON[(i // 4) - 1]
        w.append(w[i - 4] ^ temp)
    return w


def _aes128_inv_mix_word(w: int) -> int:
    b0, b1, b2, b3 = (w >> 24) & 0xFF, (w >> 16) & 0xFF, (w >> 8) & 0xFF, w & 0xFF
    return _TD0[_AES_SBOX[b0]] ^ _TD1[_AES_SBOX[b1]] ^ _TD2[_AES_SBOX[b2]] ^ _TD3[_AES_SBOX[b3]]


def aes128_ecb_encrypt_pkcs7(plaintext: bytes, key: bytes) -> bytes:
    """Encrypt bytes with AES-128-ECB and PKCS#7 padding using Python stdlib only."""
    rk = _aes128_expand_key(key)
    pad_len = 16 - (len(plaintext) % 16)
    padded = plaintext + bytes([pad_len]) * pad_len
    te0, te1, te2, te3, sbox = _TE0, _TE1, _TE2, _TE3, _AES_SBOX
    out = bytearray(len(padded))
    pack_into = struct.pack_into
    unpack_from = struct.unpack_from
    for off in range(0, len(padded), 16):
        s0, s1, s2, s3 = unpack_from(">4I", padded, off)
        s0 ^= rk[0]
        s1 ^= rk[1]
        s2 ^= rk[2]
        s3 ^= rk[3]
        for r in range(4, 40, 4):
            t0 = te0[(s0 >> 24) & 0xFF] ^ te1[(s1 >> 16) & 0xFF] ^ te2[(s2 >> 8) & 0xFF] ^ te3[s3 & 0xFF] ^ rk[r]
            t1 = te0[(s1 >> 24) & 0xFF] ^ te1[(s2 >> 16) & 0xFF] ^ te2[(s3 >> 8) & 0xFF] ^ te3[s0 & 0xFF] ^ rk[r + 1]
            t2 = te0[(s2 >> 24) & 0xFF] ^ te1[(s3 >> 16) & 0xFF] ^ te2[(s0 >> 8) & 0xFF] ^ te3[s1 & 0xFF] ^ rk[r + 2]
            t3 = te0[(s3 >> 24) & 0xFF] ^ te1[(s0 >> 16) & 0xFF] ^ te2[(s1 >> 8) & 0xFF] ^ te3[s2 & 0xFF] ^ rk[r + 3]
            s0, s1, s2, s3 = t0, t1, t2, t3
        c0 = ((sbox[(s0 >> 24) & 0xFF] << 24) | (sbox[(s1 >> 16) & 0xFF] << 16) | (sbox[(s2 >> 8) & 0xFF] << 8) | sbox[s3 & 0xFF]) ^ rk[40]
        c1 = ((sbox[(s1 >> 24) & 0xFF] << 24) | (sbox[(s2 >> 16) & 0xFF] << 16) | (sbox[(s3 >> 8) & 0xFF] << 8) | sbox[s0 & 0xFF]) ^ rk[41]
        c2 = ((sbox[(s2 >> 24) & 0xFF] << 24) | (sbox[(s3 >> 16) & 0xFF] << 16) | (sbox[(s0 >> 8) & 0xFF] << 8) | sbox[s1 & 0xFF]) ^ rk[42]
        c3 = ((sbox[(s3 >> 24) & 0xFF] << 24) | (sbox[(s0 >> 16) & 0xFF] << 16) | (sbox[(s1 >> 8) & 0xFF] << 8) | sbox[s2 & 0xFF]) ^ rk[43]
        pack_into(">4I", out, off, c0, c1, c2, c3)
    return bytes(out)


def aes128_ecb_decrypt_pkcs7(ciphertext: bytes, key: bytes) -> bytes:
    """Decrypt AES-128-ECB + PKCS#7 bytes using Python stdlib only."""
    if not ciphertext or (len(ciphertext) % 16) != 0:
        raise ValueError("AES-128 密文长度必须是 16 字节的正整数倍")
    rk = _aes128_expand_key(key)
    dk = [0] * 44
    dk[0:4] = rk[40:44]
    dk[40:44] = rk[0:4]
    for r in range(1, 10):
        src = (10 - r) * 4
        dst = r * 4
        dk[dst] = _aes128_inv_mix_word(rk[src])
        dk[dst + 1] = _aes128_inv_mix_word(rk[src + 1])
        dk[dst + 2] = _aes128_inv_mix_word(rk[src + 2])
        dk[dst + 3] = _aes128_inv_mix_word(rk[src + 3])
    td0, td1, td2, td3, inv_sbox = _TD0, _TD1, _TD2, _TD3, _AES_INV_SBOX
    out = bytearray(len(ciphertext))
    pack_into = struct.pack_into
    unpack_from = struct.unpack_from
    for off in range(0, len(ciphertext), 16):
        s0, s1, s2, s3 = unpack_from(">4I", ciphertext, off)
        s0 ^= dk[0]
        s1 ^= dk[1]
        s2 ^= dk[2]
        s3 ^= dk[3]
        for r in range(4, 40, 4):
            t0 = td0[(s0 >> 24) & 0xFF] ^ td1[(s3 >> 16) & 0xFF] ^ td2[(s2 >> 8) & 0xFF] ^ td3[s1 & 0xFF] ^ dk[r]
            t1 = td0[(s1 >> 24) & 0xFF] ^ td1[(s0 >> 16) & 0xFF] ^ td2[(s3 >> 8) & 0xFF] ^ td3[s2 & 0xFF] ^ dk[r + 1]
            t2 = td0[(s2 >> 24) & 0xFF] ^ td1[(s1 >> 16) & 0xFF] ^ td2[(s0 >> 8) & 0xFF] ^ td3[s3 & 0xFF] ^ dk[r + 2]
            t3 = td0[(s3 >> 24) & 0xFF] ^ td1[(s2 >> 16) & 0xFF] ^ td2[(s1 >> 8) & 0xFF] ^ td3[s0 & 0xFF] ^ dk[r + 3]
            s0, s1, s2, s3 = t0, t1, t2, t3
        p0 = ((inv_sbox[(s0 >> 24) & 0xFF] << 24) | (inv_sbox[(s3 >> 16) & 0xFF] << 16) | (inv_sbox[(s2 >> 8) & 0xFF] << 8) | inv_sbox[s1 & 0xFF]) ^ dk[40]
        p1 = ((inv_sbox[(s1 >> 24) & 0xFF] << 24) | (inv_sbox[(s0 >> 16) & 0xFF] << 16) | (inv_sbox[(s3 >> 8) & 0xFF] << 8) | inv_sbox[s2 & 0xFF]) ^ dk[41]
        p2 = ((inv_sbox[(s2 >> 24) & 0xFF] << 24) | (inv_sbox[(s1 >> 16) & 0xFF] << 16) | (inv_sbox[(s0 >> 8) & 0xFF] << 8) | inv_sbox[s3 & 0xFF]) ^ dk[42]
        p3 = ((inv_sbox[(s3 >> 24) & 0xFF] << 24) | (inv_sbox[(s2 >> 16) & 0xFF] << 16) | (inv_sbox[(s1 >> 8) & 0xFF] << 8) | inv_sbox[s0 & 0xFF]) ^ dk[43]
        pack_into(">4I", out, off, p0, p1, p2, p3)
    pad = out[-1]
    if pad < 1 or pad > 16 or any(b != pad for b in out[-pad:]):
        raise ValueError("PKCS#7 填充校验失败")
    return bytes(out[:-pad])


def _format_file_size(num_bytes: int) -> str:
    n = max(0, int(num_bytes or 0))
    if n < 1024:
        return f"{n} B"
    if n < 1024 * 1024:
        return f"{n / 1024:.1f} KB"
    return f"{n / (1024 * 1024):.1f} MB"


def is_allowed_wechat_base_url(url: str) -> bool:
    """Allow only official Tencent WeChat iLink hosts (or loopback for local testing)."""
    raw = (url or "").strip()
    if not raw:
        return True
    parsed = urllib.parse.urlsplit(raw)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()
    if not host:
        return False
    if scheme == "https" and (host in _ALLOWED_WECHAT_HOSTS or host.endswith(".weixin.qq.com")):
        return True
    if scheme in ("http", "https") and host in ("127.0.0.1", "localhost", "::1"):
        return True
    return False


def mask_identifier(val: str) -> str:
    s = (val or "").strip()
    if not s:
        return ""
    if len(s) <= 6:
        return s[:1] + "••••"
    return f"{s[:3]}••••{s[-4:]}"


def _random_wechat_uin_header() -> str:
    raw_u32 = random.randint(1, 0xFFFFFFFF)
    return base64.b64encode(str(raw_u32).encode("ascii")).decode("ascii")


def _chunk_text(text: str, max_len: int = 1800) -> list[str]:
    clean = (text or "").strip()
    if not clean:
        return []
    if len(clean) <= max_len:
        return [clean]
    chunks: list[str] = []
    cur = clean
    while len(cur) > max_len:
        cut = cur.rfind("\n", 0, max_len)
        if cut < max_len // 2:
            cut = max_len
        chunks.append(cur[:cut].strip())
        cur = cur[cut:].strip()
    if cur:
        chunks.append(cur)
    return chunks


class ExternalSecretStore:
    """Isolated 0600 host-local credentials file under `<data_dir>/external_secrets.json` (never inside `.unitable/`)."""

    def __init__(self, data_dir: pathlib.Path):
        self._path = pathlib.Path(data_dir).expanduser().resolve() / "external_secrets.json"
        self._lock = threading.RLock()

    @property
    def path(self) -> pathlib.Path:
        return self._path

    def _read_all(self) -> dict[str, Any]:
        if not self._path.exists():
            return {}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except Exception:
            return {}

    def _write_all(self, data: dict[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(f".{self._path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
        raw = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        try:
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, raw)
            finally:
                os.close(fd)
            try:
                os.chmod(tmp, 0o600)
            except Exception:
                pass
            tmp.replace(self._path)
            try:
                os.chmod(self._path, 0o600)
            except Exception:
                pass
        except Exception:
            try:
                tmp.unlink(missing_ok=True)
            except Exception:
                pass
            raise

    def get(self, connector_id: str) -> dict[str, Any]:
        with self._lock:
            return dict(self._read_all().get(connector_id) or {})

    def set(self, connector_id: str, payload: dict[str, Any]) -> None:
        with self._lock:
            all_sec = self._read_all()
            all_sec[connector_id] = dict(payload)
            self._write_all(all_sec)

    def delete(self, connector_id: str) -> None:
        with self._lock:
            all_sec = self._read_all()
            if connector_id in all_sec:
                del all_sec[connector_id]
                self._write_all(all_sec)


class WeChatILinkClient:
    """Pure stdlib HTTP client for Tencent WeChat OpenClaw official iLink Bot protocol (`ilinkai.weixin.qq.com`)."""

    def __init__(self, default_base_url: str = DEFAULT_WECHAT_ILINK_BASE):
        self.default_base_url = (default_base_url or DEFAULT_WECHAT_ILINK_BASE).rstrip("/")

    def _base(self, override: str = "") -> str:
        return ((override or "").strip() or self.default_base_url).rstrip("/")

    def _request_json(
        self,
        method: str,
        url: str,
        *,
        body: dict[str, Any] | None = None,
        bot_token: str = "",
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        headers = {
            "Accept": "application/json",
            "User-Agent": "UniTable/1.1 (OpenClaw-WeChat-Compatible)",
            "X-WECHAT-UIN": _random_wechat_uin_header(),
        }
        data_bytes: bytes | None = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
        if bot_token:
            headers["AuthorizationType"] = "ilink_bot_token"
            headers["Authorization"] = f"Bearer {bot_token}"

        req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method.upper())
        ctx = ssl.create_default_context() if url.startswith("https://") else None
        try:
            if _is_loopback_url(url):
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                resp_cm = opener.open(req, timeout=timeout)
            else:
                resp_cm = urllib.request.urlopen(req, timeout=timeout, context=ctx)
            with resp_cm as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                if not raw.strip():
                    return {"ret": 0}
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, dict) else {"raw": parsed}
        except urllib.error.HTTPError as he:
            err_body = ""
            try:
                err_body = he.read().decode("utf-8", errors="replace")[:260]
            except Exception:
                pass
            raise RuntimeError(f"微信通道接口返回 HTTP {he.code}：{err_body or he.reason}") from he
        except urllib.error.URLError as ue:
            raise RuntimeError(f"无法连接微信官方通道地址（{ue.reason}）") from ue
        except TimeoutError as te:
            raise TimeoutError("微信通道长轮询超时") from te

    def get_bot_qrcode(self, *, base_url: str = "", bot_type: int = 3) -> dict[str, Any]:
        url = f"{self._base(base_url)}/ilink/bot/get_bot_qrcode?bot_type={int(bot_type)}"
        data = self._request_json("GET", url, timeout=12.0)
        qrcode = str(data.get("qrcode") or data.get("qr_code") or "").strip()
        qr_content = str(data.get("qrcode_img_content") or data.get("url") or "").strip()
        if not qrcode or not qr_content:
            raise RuntimeError(f"未获取到有效微信绑定二维码（返回：{json.dumps(data, ensure_ascii=False)[:180]}）")
        return {"qrcode": qrcode, "qrcode_img_content": qr_content, "raw": data}

    def get_qrcode_status(self, qrcode: str, *, base_url: str = "") -> dict[str, Any]:
        q = urllib.parse.urlencode({"qrcode": qrcode})
        url = f"{self._base(base_url)}/ilink/bot/get_qrcode_status?{q}"
        try:
            data = self._request_json("GET", url, timeout=22.0)
        except TimeoutError:
            # Tencent iLink `get_qrcode_status` is a ~35s long-poll endpoint; read timeout means still waiting for scan.
            return {
                "status": "wait",
                "bot_token": "",
                "ilink_bot_id": "",
                "ilink_user_id": "",
                "baseurl": "",
                "raw": {},
            }
        st = str(data.get("status") or "wait").strip().lower()
        return {
            "status": st,
            "bot_token": str(data.get("bot_token") or "").strip(),
            "ilink_bot_id": str(data.get("ilink_bot_id") or "").strip(),
            "ilink_user_id": str(data.get("ilink_user_id") or "").strip(),
            "baseurl": str(data.get("baseurl") or data.get("base_url") or "").strip(),
            "raw": data,
        }

    def get_updates(
        self,
        *,
        bot_token: str,
        get_updates_buf: str = "",
        base_url: str = "",
        timeout: float = 38.0,
    ) -> dict[str, Any]:
        url = f"{self._base(base_url)}/ilink/bot/getupdates"
        payload = {
            "get_updates_buf": str(get_updates_buf or ""),
            "base_info": {"channel_version": WECHAT_CHANNEL_VERSION},
        }
        return self._request_json("POST", url, body=payload, bot_token=bot_token, timeout=timeout)

    def send_message(
        self,
        *,
        bot_token: str,
        to_user_id: str,
        text: str,
        context_token: str,
        base_url: str = "",
    ) -> list[dict[str, Any]]:
        url = f"{self._base(base_url)}/ilink/bot/sendmessage"
        chunks = _chunk_text(text, max_len=1800)
        results: list[dict[str, Any]] = []
        for ch in chunks:
            payload = {
                "msg": {
                    "from_user_id": "",
                    "to_user_id": to_user_id,
                    "client_id": f"unitable-{uuid.uuid4().hex[:14]}",
                    "message_type": 2,
                    "message_state": 2,
                    "context_token": context_token,
                    "item_list": [{"type": 1, "text_item": {"text": ch}}],
                },
                "base_info": {"channel_version": WECHAT_CHANNEL_VERSION},
            }
            res = self._request_json("POST", url, body=payload, bot_token=bot_token, timeout=15.0)
            results.append(res)
        return results

    def get_upload_url(
        self,
        *,
        bot_token: str,
        to_user_id: str,
        filekey: str,
        media_type: int,
        rawsize: int,
        rawfilemd5: str,
        filesize: int,
        aeskey_hex: str,
        base_url: str = "",
    ) -> dict[str, Any]:
        url = f"{self._base(base_url)}/ilink/bot/getuploadurl"
        payload = {
            "filekey": filekey,
            "media_type": int(media_type),
            "to_user_id": to_user_id,
            "rawsize": int(rawsize),
            "rawfilemd5": rawfilemd5,
            "filesize": int(filesize),
            "no_need_thumb": True,
            "aeskey": aeskey_hex,
            "base_info": {"channel_version": WECHAT_CHANNEL_VERSION},
        }
        return self._request_json("POST", url, body=payload, bot_token=bot_token, timeout=20.0)

    def upload_encrypted_media(
        self,
        *,
        upload_url: str,
        ciphertext: bytes,
        timeout: float = 60.0,
    ) -> str:
        if not is_allowed_wechat_cdn_url(upload_url):
            raise RuntimeError("微信媒体上传地址不在官方域名白名单内，已拦截上传。")
        headers = {
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(ciphertext)),
            "User-Agent": "UniTable/1.1 (OpenClaw-WeChat-Compatible)",
        }
        req = urllib.request.Request(upload_url, data=ciphertext, headers=headers, method="POST")
        ctx = ssl.create_default_context() if upload_url.startswith("https://") else None
        try:
            if _is_loopback_url(upload_url):
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                resp_cm = opener.open(req, timeout=timeout)
            else:
                resp_cm = urllib.request.urlopen(req, timeout=timeout, context=ctx)
            with resp_cm as resp:
                resp.read()
                enc_param = str(resp.headers.get("x-encrypted-param") or "").strip()
                if not enc_param:
                    raise RuntimeError("微信媒体服务器未返回 x-encrypted-param 上传凭据。")
                return enc_param
        except urllib.error.HTTPError as he:
            err_body = ""
            try:
                err_body = he.read().decode("utf-8", errors="replace")[:260]
            except Exception:
                pass
            raise RuntimeError(f"微信文件上传失败（HTTP {he.code}）：{err_body or he.reason}") from he
        except urllib.error.URLError as ue:
            raise RuntimeError(f"无法连接微信媒体上传服务器（{ue.reason}）") from ue

    def send_media_file(
        self,
        *,
        bot_token: str,
        to_user_id: str,
        file_path: str | pathlib.Path,
        context_token: str,
        display_name: str = "",
        base_url: str = "",
        cdn_base_url: str = "",
    ) -> dict[str, Any]:
        fpath = pathlib.Path(file_path).expanduser().resolve()
        if not fpath.exists() or not fpath.is_file():
            raise FileNotFoundError(f"找不到要发送的文件：{fpath.name}")
        raw_bytes = fpath.read_bytes()
        rawsize = len(raw_bytes)
        if rawsize == 0:
            raise ValueError(f"文件「{fpath.name}」为空文件，无法发送到微信。")
        if rawsize > MAX_WECHAT_UPLOAD_BYTES:
            raise ValueError(
                f"文件「{fpath.name}」（{_format_file_size(rawsize)}）超过微信单文件上传上限（{_format_file_size(MAX_WECHAT_UPLOAD_BYTES)}）。"
            )

        fname = (display_name or "").strip() or fpath.name
        is_image = fpath.suffix.lower() in _WECHAT_IMAGE_EXTS
        media_type = 1 if is_image else 3  # 1=Image, 2=Video, 3=File, 4=Voice
        aes_key_raw = os.urandom(16)
        aes_key_hex = aes_key_raw.hex()
        filekey = os.urandom(16).hex()
        rawfilemd5 = hashlib.md5(raw_bytes).hexdigest()
        ciphertext = aes128_ecb_encrypt_pkcs7(raw_bytes, aes_key_raw)
        filesize = len(ciphertext)

        up_res = self.get_upload_url(
            bot_token=bot_token,
            to_user_id=to_user_id,
            filekey=filekey,
            media_type=media_type,
            rawsize=rawsize,
            rawfilemd5=rawfilemd5,
            filesize=filesize,
            aeskey_hex=aes_key_hex,
            base_url=base_url,
        )
        upload_full_url = str(up_res.get("upload_full_url") or "").strip()
        upload_param = str(up_res.get("upload_param") or "").strip()
        if upload_full_url:
            target_upload_url = upload_full_url
        elif upload_param:
            eff_base = self._base(base_url)
            if cdn_base_url:
                eff_cdn = cdn_base_url.rstrip("/")
            elif _is_loopback_url(eff_base):
                eff_cdn = f"{eff_base}/c2c"
            else:
                eff_cdn = DEFAULT_WECHAT_CDN_BASE
            q = urllib.parse.urlencode({"encrypted_query_param": upload_param, "filekey": filekey})
            target_upload_url = f"{eff_cdn}/upload?{q}"
        else:
            raise RuntimeError(f"微信接口未返回有效上传参数（返回：{json.dumps(up_res, ensure_ascii=False)[:180]}）")

        encrypt_query_param = self.upload_encrypted_media(
            upload_url=target_upload_url,
            ciphertext=ciphertext,
        )
        # Official openclaw-weixin outbound convention: base64 of the 32-char lowercase hex AES key.
        aes_key_b64 = base64.b64encode(aes_key_hex.encode("ascii")).decode("ascii")
        media_ref = {
            "encrypt_query_param": encrypt_query_param,
            "aes_key": aes_key_b64,
            "encrypt_type": 1,
        }
        if is_image:
            item_obj: dict[str, Any] = {
                "type": 2,
                "image_item": {
                    "media": media_ref,
                    "mid_size": filesize,
                },
            }
        else:
            item_obj = {
                "type": 4,
                "file_item": {
                    "media": media_ref,
                    "file_name": fname,
                    "len": str(rawsize),
                },
            }

        send_url = f"{self._base(base_url)}/ilink/bot/sendmessage"
        payload = {
            "msg": {
                "from_user_id": "",
                "to_user_id": to_user_id,
                "client_id": f"unitable-{uuid.uuid4().hex[:14]}",
                "message_type": 2,
                "message_state": 2,
                "context_token": context_token,
                "item_list": [item_obj],
            },
            "base_info": {"channel_version": WECHAT_CHANNEL_VERSION},
        }
        res = self._request_json("POST", send_url, body=payload, bot_token=bot_token, timeout=20.0)
        return {
            "ok": True,
            "file_name": fname,
            "rawsize": rawsize,
            "is_image": is_image,
            "response": res,
        }

    def send_typing(
        self,
        *,
        bot_token: str,
        to_user_id: str,
        context_token: str,
        status: int = 1,
        base_url: str = "",
    ) -> None:
        url = f"{self._base(base_url)}/ilink/bot/sendtyping"
        payload = {
            "to_user_id": to_user_id,
            "context_token": context_token,
            "status": int(status),
            "base_info": {"channel_version": WECHAT_CHANNEL_VERSION},
        }
        try:
            self._request_json("POST", url, body=payload, bot_token=bot_token, timeout=5.0)
        except Exception:
            pass


def _default_wechat_config() -> dict[str, Any]:
    return {
        "api_base_url": DEFAULT_WECHAT_ILINK_BASE,
        "receive_enabled": False,
        "routing_mode": "butler",  # "butler" | "group" | "inbox_only"
        "target_group_id": "",
        "authorized_butler": True,
        "authorized_group_ids": [],
        "direct_owner_send": True,
        "push_pending_cards": True,
        "approved_contacts": [],  # list of {sender_id, label, added_at}
        "active_route_by_sender": {},  # sender_id -> {"mode": "butler"|"group", "group_id": str}
        "context_tokens": {},  # sender_id -> last valid context_token
        "get_updates_buf": "",
        "last_poll_at": "",
        "last_error": "",
    }


def extract_wechat_msg_text(msg: dict[str, Any]) -> str:
    parts: list[str] = []
    for item in msg.get("item_list") or []:
        if not isinstance(item, dict):
            continue
        itype = int(item.get("type") or 0)
        if itype == 1:
            t = str(((item.get("text_item") or {}).get("text")) or "").strip()
            if t:
                parts.append(t)
        elif itype == 2:
            parts.append("[收到图片消息]")
        elif itype == 3:
            v_txt = str(((item.get("voice_item") or {}).get("text")) or "").strip()
            parts.append(v_txt if v_txt else "[收到语音消息]")
        elif itype == 4:
            fname = str(((item.get("file_item") or {}).get("file_name")) or "文件")
            parts.append(f"[收到文件：{fname}]")
    if not parts and msg.get("content"):
        parts.append(str(msg.get("content")).strip())
    return "\n".join(parts).strip()


class ExternalToolsManager:
    """Unified External Software Tools gateway, WeChat OpenClaw channel manager, and remote approval router."""

    def __init__(
        self,
        db: UniTableDB,
        *,
        wechat_base_url: str = DEFAULT_WECHAT_ILINK_BASE,
    ):
        self.db = db
        self.secrets = ExternalSecretStore(db.data_dir)
        self.wechat_client = WeChatILinkClient(default_base_url=wechat_base_url)
        self._orch: Any = None
        self._user_comm: Any = None
        self._broadcaster: Callable[[dict[str, Any]], None] | None = None
        self._poll_task: asyncio.Task[None] | None = None
        self._pending_qr: dict[str, dict[str, Any]] = {}
        self._temp_authorized_scopes: dict[str, dict[str, Any]] = {}
        self.web_tools = ExternalWebToolsEngine(db, on_state_change=self._emit_updated)
        self._ensure_defaults()

    def attach_runtime(
        self,
        orch: Any,
        broadcaster: Callable[[dict[str, Any]], None] | None = None,
        *,
        user_comm: Any = None,
    ) -> None:
        self._orch = orch
        self._broadcaster = broadcaster
        if user_comm is not None:
            self._user_comm = user_comm
        self.web_tools.attach_runtime(orch, broadcaster, user_comm=user_comm)

    def _emit_updated(self) -> None:
        if self._broadcaster:
            try:
                self._broadcaster(
                    {
                        "type": "external_tools_updated",
                        "wechat": self.get_wechat_status(),
                        "browser_bridge": self.web_tools.get_browser_bridge_status(probe=False),
                        "web_tools": self.web_tools.list_web_tools(probe_bridge=False),
                    }
                )
            except Exception:
                pass

    def _ensure_defaults(self) -> dict[str, Any]:
        cur = self.db.get_external_connector(WECHAT_CONNECTOR_ID)
        if not cur:
            cfg = _default_wechat_config()
            cfg["api_base_url"] = self.wechat_client.default_base_url
            return self.db.upsert_external_connector(
                WECHAT_CONNECTOR_ID,
                kind="wechat_ilink",
                name="微信（OpenClaw 官方通道）",
                enabled=False,
                status="disconnected",
                replace_config=cfg,
            )
        merged = _default_wechat_config()
        merged.update(cur.get("config") or {})
        return {**cur, "config": merged}

    def _detect_local_openclaw_dir(self) -> bool:
        try:
            return (pathlib.Path.home() / ".openclaw").exists()
        except Exception:
            return False

    def _get_wechat_credentials(self) -> dict[str, Any]:
        return self.secrets.get(WECHAT_CONNECTOR_ID)

    def _effective_base_url(self, cfg: dict[str, Any], creds: dict[str, Any]) -> str:
        c_base = str(creds.get("base_url") or "").strip()
        cfg_base = str(cfg.get("api_base_url") or "").strip()
        if cfg_base and cfg_base != DEFAULT_WECHAT_ILINK_BASE and is_allowed_wechat_base_url(cfg_base):
            return cfg_base
        if c_base and is_allowed_wechat_base_url(c_base):
            return c_base
        if cfg_base and is_allowed_wechat_base_url(cfg_base):
            return cfg_base
        return self.wechat_client.default_base_url

    # -------------------- Public Redacted Status & Config --------------------
    def get_wechat_status(self) -> dict[str, Any]:
        conn = self._ensure_defaults()
        cfg = dict(conn.get("config") or {})
        creds = self._get_wechat_credentials()
        has_token = bool(creds.get("bot_token"))
        owner_uid = str(creds.get("ilink_user_id") or "")
        bot_id = str(creds.get("ilink_bot_id") or "")
        ctx_map = dict(cfg.get("context_tokens") or {})
        inbox = self.db.list_external_inbox(WECHAT_CONNECTOR_ID, limit=30)
        pending_contacts_map: dict[str, dict[str, Any]] = {}
        for row in inbox:
            if row.get("status") == "pending_approval":
                sid = row["sender_id"]
                if sid not in pending_contacts_map:
                    pending_contacts_map[sid] = {
                        "sender_id": sid,
                        "sender_masked": mask_identifier(sid),
                        "last_text": row.get("text", "")[:120],
                        "last_at": row.get("created_at", ""),
                        "msg_id": row.get("id", ""),
                    }
        safe_inbox = [
            {
                "id": r["id"],
                "sender_id": r["sender_id"],
                "sender_label": r.get("sender_label") or ("我（已绑定本人）" if owner_uid and r["sender_id"] == owner_uid else mask_identifier(r["sender_id"])),
                "text": r.get("text", ""),
                "status": r.get("status", "received"),
                "routed_target": r.get("routed_target", ""),
                "reply_text": r.get("reply_text", ""),
                "created_at": r.get("created_at", ""),
            }
            for r in inbox
        ]
        approved = []
        for c in cfg.get("approved_contacts") or []:
            sid = str(c.get("sender_id") or "")
            if not sid:
                continue
            approved.append(
                {
                    "sender_id": sid,
                    "sender_masked": mask_identifier(sid),
                    "label": str(c.get("label") or mask_identifier(sid)),
                    "has_reply_channel": bool(ctx_map.get(sid)),
                    "added_at": str(c.get("added_at") or ""),
                }
            )
        return {
            "id": WECHAT_CONNECTOR_ID,
            "kind": "wechat_ilink",
            "name_zh": "微信（OpenClaw 官方通道）",
            "name_en": "WeChat (OpenClaw Official Channel)",
            "status": "connected" if has_token else "disconnected",
            "enabled": bool(conn.get("enabled")) and has_token,
            "has_token": has_token,
            "bot_id_masked": mask_identifier(bot_id),
            "owner_user_masked": mask_identifier(owner_uid),
            "owner_has_reply_channel": bool(owner_uid and ctx_map.get(owner_uid)),
            "receive_enabled": bool(cfg.get("receive_enabled")) and has_token,
            "polling_active": bool(self._poll_task and not self._poll_task.done()),
            "routing_mode": str(cfg.get("routing_mode") or "butler"),
            "target_group_id": str(cfg.get("target_group_id") or ""),
            "authorized_butler": bool(cfg.get("authorized_butler", True)),
            "authorized_group_ids": list(cfg.get("authorized_group_ids") or []),
            "direct_owner_send": bool(cfg.get("direct_owner_send", True)),
            "push_pending_cards": bool(cfg.get("push_pending_cards", True)),
            "api_base_url": str(cfg.get("api_base_url") or DEFAULT_WECHAT_ILINK_BASE),
            "last_poll_at": str(cfg.get("last_poll_at") or ""),
            "last_error": str(cfg.get("last_error") or ""),
            "local_openclaw_detected": self._detect_local_openclaw_dir(),
            "approved_contacts": approved,
            "pending_contacts": list(pending_contacts_map.values()),
            "recent_inbox": safe_inbox[:20],
            "audit_logs": self.db.list_external_audit_logs(WECHAT_CONNECTOR_ID, limit=30),
        }

    def list_connectors_for_catalog(self) -> list[dict[str, Any]]:
        return [self.get_wechat_status(), *self.web_tools.list_web_tools(probe_bridge=False)]

    # -------------------- QR Binding Lifecycle --------------------
    async def start_wechat_qr(self) -> dict[str, Any]:
        conn = self._ensure_defaults()
        cfg = conn.get("config") or {}
        base_url = str(cfg.get("api_base_url") or self.wechat_client.default_base_url)
        loop = asyncio.get_running_loop()
        qr_res = await loop.run_in_executor(None, lambda: self.wechat_client.get_bot_qrcode(base_url=base_url))
        qrcode = qr_res["qrcode"]
        self._pending_qr[qrcode] = {"created_at": time.time(), "base_url": base_url}
        self.db.add_external_audit_log(
            WECHAT_CONNECTOR_ID,
            direction="tool_call",
            actor="user",
            target="wechat_qr_login",
            summary="生成微信（OpenClaw 官方通道）绑定二维码",
            status="ok",
        )
        return {
            "ok": True,
            "qrcode": qrcode,
            "qr_content": qr_res["qrcode_img_content"],
            "status": "wait",
        }

    async def poll_wechat_qr(self, qrcode: str) -> dict[str, Any]:
        code = (qrcode or "").strip()
        if not code:
            raise ValueError("缺少二维码会话标识 qrcode")
        conn = self._ensure_defaults()
        cfg = conn.get("config") or {}
        meta = self._pending_qr.get(code) or {}
        base_url = str(meta.get("base_url") or cfg.get("api_base_url") or self.wechat_client.default_base_url)
        loop = asyncio.get_running_loop()
        st_res = await loop.run_in_executor(None, lambda: self.wechat_client.get_qrcode_status(code, base_url=base_url))
        st = st_res["status"]

        if st == "confirmed":
            token = st_res.get("bot_token") or ""
            bot_id = st_res.get("ilink_bot_id") or ""
            user_id = st_res.get("ilink_user_id") or ""
            resolved_base = st_res.get("baseurl") or base_url
            if not token:
                raise RuntimeError("扫码已确认，但微信接口未返回有效 bot_token")
            self.secrets.set(
                WECHAT_CONNECTOR_ID,
                {
                    "bot_token": token,
                    "ilink_bot_id": bot_id,
                    "ilink_user_id": user_id,
                    "base_url": resolved_base,
                    "bound_at": now_iso(),
                },
            )
            self._pending_qr.pop(code, None)
            self.db.upsert_external_connector(
                WECHAT_CONNECTOR_ID,
                kind="wechat_ilink",
                name="微信（OpenClaw 官方通道）",
                enabled=True,
                status="connected",
                config_patch={"receive_enabled": True, "last_error": "", "get_updates_buf": ""},
            )
            self.db.add_external_audit_log(
                WECHAT_CONNECTOR_ID,
                direction="tool_call",
                actor="user",
                target=mask_identifier(bot_id),
                summary=f"微信扫码绑定成功（本人账号：{mask_identifier(user_id)}）",
                status="ok",
            )
            self.start_background_polling()
            self._emit_updated()
            return {"ok": True, "status": "confirmed", "wechat": self.get_wechat_status()}

        if st == "expired":
            self._pending_qr.pop(code, None)

        return {"ok": True, "status": st}

    def update_wechat_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        conn = self._ensure_defaults()
        cur_cfg = dict(conn.get("config") or {})
        creds = self._get_wechat_credentials()
        has_token = bool(creds.get("bot_token"))

        if "routing_mode" in patch:
            rm = str(patch["routing_mode"] or "butler").strip()
            if rm not in ("butler", "group", "inbox_only"):
                raise ValueError("来信处理策略仅支持 butler、group 或 inbox_only")
            cur_cfg["routing_mode"] = rm
        if "target_group_id" in patch:
            cur_cfg["target_group_id"] = str(patch["target_group_id"] or "").strip()
        if "authorized_butler" in patch:
            cur_cfg["authorized_butler"] = bool(patch["authorized_butler"])
        if "authorized_group_ids" in patch:
            raw_ids = patch.get("authorized_group_ids") or []
            cur_cfg["authorized_group_ids"] = [str(x).strip() for x in raw_ids if str(x).strip()]
        if "direct_owner_send" in patch:
            cur_cfg["direct_owner_send"] = bool(patch["direct_owner_send"])
        if "push_pending_cards" in patch:
            cur_cfg["push_pending_cards"] = bool(patch["push_pending_cards"])
        if "receive_enabled" in patch:
            cur_cfg["receive_enabled"] = bool(patch["receive_enabled"])
        if "api_base_url" in patch:
            u = str(patch["api_base_url"] or "").strip().rstrip("/")
            if u and not is_allowed_wechat_base_url(u):
                raise ValueError("出于凭据安全限制，微信通道地址仅允许官方域名（https://ilinkai.weixin.qq.com 或 *.weixin.qq.com）或本机测试地址")
            cur_cfg["api_base_url"] = u or DEFAULT_WECHAT_ILINK_BASE

        enabled_val = bool(patch["enabled"]) if "enabled" in patch else (bool(conn.get("enabled")) or has_token)
        self.db.upsert_external_connector(
            WECHAT_CONNECTOR_ID,
            kind="wechat_ilink",
            name="微信（OpenClaw 官方通道）",
            enabled=enabled_val and has_token,
            status="connected" if has_token else "disconnected",
            replace_config=cur_cfg,
        )
        if has_token and cur_cfg.get("receive_enabled"):
            self.start_background_polling()
        else:
            self.stop_background_polling()
        self._emit_updated()
        return self.get_wechat_status()

    def disconnect_wechat(self) -> dict[str, Any]:
        self.stop_background_polling()
        self.secrets.delete(WECHAT_CONNECTOR_ID)
        conn = self._ensure_defaults()
        cur_cfg = dict(conn.get("config") or {})
        cur_cfg["receive_enabled"] = False
        cur_cfg["get_updates_buf"] = ""
        cur_cfg["context_tokens"] = {}
        cur_cfg["last_error"] = ""
        self.db.upsert_external_connector(
            WECHAT_CONNECTOR_ID,
            kind="wechat_ilink",
            name="微信（OpenClaw 官方通道）",
            enabled=False,
            status="disconnected",
            replace_config=cur_cfg,
        )
        self.db.add_external_audit_log(
            WECHAT_CONNECTOR_ID,
            direction="tool_call",
            actor="user",
            target="wechat_openclaw",
            summary="已断开微信绑定并清除本机凭据",
            status="ok",
        )
        self._emit_updated()
        return self.get_wechat_status()

    # -------------------- Contact Whitelist Management --------------------
    def approve_wechat_contact(self, sender_id: str, label: str = "") -> dict[str, Any]:
        sid = (sender_id or "").strip()
        if not sid:
            raise ValueError("缺少发送者标识 sender_id")
        conn = self._ensure_defaults()
        cfg = dict(conn.get("config") or {})
        approved = list(cfg.get("approved_contacts") or [])
        lbl = (label or "").strip() or mask_identifier(sid)
        existing = next((c for c in approved if c.get("sender_id") == sid), None)
        if existing:
            existing["label"] = lbl
        else:
            approved.append({"sender_id": sid, "label": lbl, "added_at": now_iso()})
        cfg["approved_contacts"] = approved
        self.db.upsert_external_connector(
            WECHAT_CONNECTOR_ID,
            kind="wechat_ilink",
            name="微信（OpenClaw 官方通道）",
            replace_config=cfg,
        )
        for row in self.db.list_external_inbox(WECHAT_CONNECTOR_ID, limit=50, status="pending_approval"):
            if row["sender_id"] == sid:
                self.db.update_external_inbox_message(row["id"], {"status": "received", "sender_label": lbl})
        self.db.add_external_audit_log(
            WECHAT_CONNECTOR_ID,
            direction="tool_call",
            actor="user",
            target=mask_identifier(sid),
            summary=f"已批准微信联系人「{lbl}」加入白名单",
            status="ok",
        )
        self._emit_updated()
        return self.get_wechat_status()

    def remove_wechat_contact(self, sender_id: str) -> dict[str, Any]:
        sid = (sender_id or "").strip()
        conn = self._ensure_defaults()
        cfg = dict(conn.get("config") or {})
        cfg["approved_contacts"] = [c for c in (cfg.get("approved_contacts") or []) if c.get("sender_id") != sid]
        self.db.upsert_external_connector(
            WECHAT_CONNECTOR_ID,
            kind="wechat_ilink",
            name="微信（OpenClaw 官方通道）",
            replace_config=cfg,
        )
        self.db.add_external_audit_log(
            WECHAT_CONNECTOR_ID,
            direction="tool_call",
            actor="user",
            target=mask_identifier(sid),
            summary="已从微信白名单移除联系人",
            status="ok",
        )
        self._emit_updated()
        return self.get_wechat_status()

    def ignore_wechat_pending(self, sender_id: str) -> dict[str, Any]:
        sid = (sender_id or "").strip()
        for row in self.db.list_external_inbox(WECHAT_CONNECTOR_ID, limit=50, status="pending_approval"):
            if row["sender_id"] == sid:
                self.db.update_external_inbox_message(row["id"], {"status": "ignored"})
        self._emit_updated()
        return self.get_wechat_status()

    # -------------------- Scope Authorization & Toolkit Snapshot --------------------
    def is_scope_authorized(self, scope_id: str) -> bool:
        conn = self._ensure_defaults()
        creds = self._get_wechat_credentials()
        if not creds.get("bot_token") or not conn.get("enabled"):
            return False
        cfg = conn.get("config") or {}
        if scope_id == "butler":
            return bool(cfg.get("authorized_butler", True))
        sid = str(scope_id)
        if sid in self._temp_authorized_scopes:
            return True
        return sid in set(str(x) for x in (cfg.get("authorized_group_ids") or []))

    def set_group_wechat_authorization(self, group_id: str, authorized: bool) -> dict[str, Any]:
        """Persistently authorize or revoke a collaboration group's WeChat channel access."""
        gid = str(group_id or "").strip()
        if not gid:
            return {"ok": False, "error": "缺少协作组编号"}
        conn = self._ensure_defaults()
        cfg = dict(conn.get("config") or {})
        cur_ids = [str(x) for x in (cfg.get("authorized_group_ids") or []) if str(x).strip()]
        if authorized:
            if gid not in cur_ids:
                cur_ids.append(gid)
        else:
            cur_ids = [x for x in cur_ids if x != gid]
            self._temp_authorized_scopes.pop(gid, None)
        cfg["authorized_group_ids"] = cur_ids
        self.db.upsert_external_connector(
            WECHAT_CONNECTOR_ID,
            kind="wechat_ilink",
            name=str(conn.get("name") or "微信（OpenClaw 官方通道）"),
            enabled=bool(conn.get("enabled")),
            status=str(conn.get("status") or "connected"),
            replace_config=cfg,
        )
        self._emit_updated()
        return {"ok": True, "group_id": gid, "authorized": bool(authorized)}

    def grant_temp_scope_authorization(self, scope_id: str, *, reason: str = "") -> None:
        sid = str(scope_id or "").strip()
        if sid:
            self._temp_authorized_scopes[sid] = {"reason": str(reason or ""), "at": now_iso()}
            self._emit_updated()

    def revoke_temp_scope_authorization(self, scope_id: str) -> bool:
        sid = str(scope_id or "").strip()
        existed = sid in self._temp_authorized_scopes
        if existed:
            self._temp_authorized_scopes.pop(sid, None)
            self._emit_updated()
        return existed

    def get_authorized_external_tools_for_scope(self, scope_id: str) -> list[str]:
        out: list[str] = []
        if self.is_scope_authorized(scope_id):
            out.append(WECHAT_CONNECTOR_ID)
        out.extend(self.web_tools.get_authorized_web_tool_ids_for_scope(scope_id))
        return out

    def get_sanitized_inbox_snapshot(self, scope_id: str, limit: int = 30) -> list[dict[str, Any]]:
        if not self.is_scope_authorized(scope_id):
            return []
        creds = self._get_wechat_credentials()
        owner_uid = str(creds.get("ilink_user_id") or "")
        rows = self.db.list_external_inbox(WECHAT_CONNECTOR_ID, limit=limit)
        out = []
        for r in rows:
            if r.get("status") == "ignored":
                continue
            sid = r.get("sender_id") or ""
            out.append(
                {
                    "id": r["id"],
                    "connector_id": WECHAT_CONNECTOR_ID,
                    "sender_id": "owner" if (owner_uid and sid == owner_uid) else sid,
                    "sender_label": r.get("sender_label") or ("我（已绑定本人）" if (owner_uid and sid == owner_uid) else mask_identifier(sid)),
                    "text": r.get("text", ""),
                    "status": r.get("status", "received"),
                    "routed_target": r.get("routed_target", ""),
                    "reply_text": r.get("reply_text", ""),
                    "created_at": r.get("created_at", ""),
                }
            )
        return out

    # -------------------- Outbound Send & Agent Tool Evaluation --------------------
    async def send_wechat_text(
        self,
        *,
        to_user_id: str,
        text: str,
        actor: str = "system",
        context_token_override: str = "",
    ) -> dict[str, Any]:
        conn = self._ensure_defaults()
        cfg = dict(conn.get("config") or {})
        creds = self._get_wechat_credentials()
        token = str(creds.get("bot_token") or "")
        if not token:
            return {"ok": False, "error": "微信尚未完成扫码绑定，请先在「设置中心 → Tools → 外部软件 Tools」扫码连接。"}
        ctx_map = dict(cfg.get("context_tokens") or {})
        ctx_tok = (context_token_override or "").strip() or str(ctx_map.get(to_user_id) or "").strip()
        if not ctx_tok:
            return {
                "ok": False,
                "error": "该微信对话尚无有效回复令牌（context_token），请先由对方在微信向机器人发送任意一条消息建立通道后再发送。",
            }
        base_url = self._effective_base_url(cfg, creds)
        loop = asyncio.get_running_loop()
        try:
            await loop.run_in_executor(
                None,
                lambda: self.wechat_client.send_message(
                    bot_token=token,
                    to_user_id=to_user_id,
                    text=text,
                    context_token=ctx_tok,
                    base_url=base_url,
                ),
            )
            self.db.add_external_audit_log(
                WECHAT_CONNECTOR_ID,
                direction="outbound",
                actor=actor,
                target=mask_identifier(to_user_id),
                summary=text[:140],
                status="ok",
            )
            self._emit_updated()
            return {"ok": True}
        except Exception as exc:
            self.db.add_external_audit_log(
                WECHAT_CONNECTOR_ID,
                direction="outbound",
                actor=actor,
                target=mask_identifier(to_user_id),
                summary=f"发送失败：{exc}",
                status="error",
            )
            self._emit_updated()
            return {"ok": False, "error": str(exc)}

    async def send_wechat_test(self, text: str = "") -> dict[str, Any]:
        creds = self._get_wechat_credentials()
        owner_uid = str(creds.get("ilink_user_id") or "")
        if not owner_uid:
            return {"ok": False, "error": "微信尚未绑定，请先扫码绑定。"}
        msg = (text or "").strip() or "UniTable 测试消息：微信（OpenClaw 官方通道）已联通，可正常接收提醒与回复。"
        return await self.send_wechat_text(to_user_id=owner_uid, text=msg, actor="user_test")

    def _resolve_wechat_target(self, raw_target: str) -> tuple[bool, str, str, bool]:
        """Resolve `target` into `(ok, user_id, display_label, is_owner)` enforcing contact allowlist."""
        conn = self._ensure_defaults()
        cfg = conn.get("config") or {}
        creds = self._get_wechat_credentials()
        owner_uid = str(creds.get("ilink_user_id") or "")
        t = (raw_target or "owner").strip()
        if not t or t.lower() in ("owner", "me", "self", "本人", "我自己", "主人") or (owner_uid and t == owner_uid):
            if not owner_uid:
                return False, "", "微信尚未绑定本人账号", False
            return True, owner_uid, "我（已绑定本人微信）", True
        for c in cfg.get("approved_contacts") or []:
            sid = str(c.get("sender_id") or "")
            lbl = str(c.get("label") or "")
            if sid and (t == sid or (lbl and t == lbl)):
                return True, sid, lbl or mask_identifier(sid), False
        return False, "", f"接收对象「{t}」不在已批准的微信白名单内，请先在「设置中心 → Tools → 外部软件 Tools」批准该联系人。", False

    def _resolve_group_for_file(self, group_ref: str) -> tuple[dict[str, Any] | None, str]:
        ref = (group_ref or "").strip()
        if not ref:
            return None, ""
        direct = self.db.get_group(ref)
        if direct:
            return direct, ""
        groups = self.db.list_groups(include_archived=True)
        low = ref.lower()
        exact = [g for g in groups if str(g.get("name") or "").strip().lower() == low]
        if len(exact) == 1:
            return exact[0], ""
        partial = [g for g in groups if low in str(g.get("name") or "").lower() or low in str(g.get("id") or "").lower()]
        if len(partial) == 1:
            return partial[0], ""
        if len(partial) > 1:
            names = "、".join(f"「{g['name']}」({g['id']})" for g in partial[:5])
            return None, f"找到多个相近协作组（{names}），请指定更准确的协作组编号或全称。"
        return None, f"未找到与「{ref}」匹配的协作组。"

    def _check_file_within_root(self, raw_path: str, root_dir: str | pathlib.Path) -> tuple[bool, pathlib.Path | None, str]:
        ws_root = pathlib.Path(root_dir).expanduser().resolve()
        ok_p, reason_p = is_within_allowed_roots(raw_path, ws_root)
        if not ok_p:
            return False, None, reason_p or "目标文件超出允许的工作区目录边界，已拦截发送。"
        p_in = pathlib.Path(raw_path).expanduser()
        resolved = (ws_root / p_in).resolve() if not p_in.is_absolute() else p_in.resolve()
        try:
            rel_parts = resolved.relative_to(ws_root).parts
        except Exception:
            return False, None, "目标文件超出允许的工作区目录边界，已拦截发送。"
        if any(part.lower() in _FORBIDDEN_WECHAT_FILE_PARTS for part in rel_parts):
            return False, None, "不允许将平台内部目录（如 .unitable / 盲写草稿 / 凭据目录）中的文件发送到外部微信。"
        if resolved.name.lower() in _FORBIDDEN_WECHAT_FILENAMES or resolved.name.lower().endswith(".db"):
            return False, None, f"出于凭据与隐私保护，禁止将「{resolved.name}」发送到外部微信。"
        if not resolved.exists() or not resolved.is_file():
            return False, None, f"目标文件不存在或不是普通文件：{raw_path}"
        size = resolved.stat().st_size
        if size <= 0:
            return False, None, f"文件「{resolved.name}」为空文件，无法发送到微信。"
        if size > MAX_WECHAT_UPLOAD_BYTES:
            return False, None, f"文件「{resolved.name}」（{_format_file_size(size)}）超过微信单文件上限（{_format_file_size(MAX_WECHAT_UPLOAD_BYTES)}）。"
        return True, resolved, ""

    def resolve_authorized_file_for_wechat(
        self,
        *,
        scope_id: str,
        file_path: str,
        source_group: str = "",
    ) -> tuple[bool, pathlib.Path | None, str, str]:
        """Resolve and validate a local file for outbound WeChat sending.
        Returns `(ok, resolved_path, source_group_label, error_message)`.
        """
        raw_fp = (file_path or "").strip()
        if not raw_fp:
            return False, None, "", "未指定要发送的文件路径。"

        if scope_id != "butler":
            own_grp = self.db.get_group(scope_id)
            if not own_grp:
                return False, None, "", "未找到当前协作组信息，无法校验文件权限。"
            if source_group and source_group.strip() not in (own_grp["id"], own_grp.get("name", "")):
                return False, None, "", "单群成员只能发送本协作组工作区内的文件，已拦截跨群文件外发。"
            folder = str(own_grp.get("folder_path") or "").strip()
            if not folder:
                return False, None, "", "当前协作组未绑定本地目录，无法发送本地文件。"
            ok_f, resolved, err_f = self._check_file_within_root(raw_fp, folder)
            if not ok_f or resolved is None:
                return False, None, "", err_f
            return True, resolved, str(own_grp.get("name") or own_grp["id"]), ""

        # Global Butler (`scope_id == "butler"`): read-only access to registered group workspaces & `_butler`.
        if source_group:
            grp, g_err = self._resolve_group_for_file(source_group)
            if not grp:
                return False, None, "", g_err
            folder = str(grp.get("folder_path") or "").strip()
            if not folder:
                return False, None, "", f"协作组「{grp.get('name', grp['id'])}」未绑定本地目录。"
            ok_f, resolved, err_f = self._check_file_within_root(raw_fp, folder)
            if not ok_f or resolved is None:
                return False, None, "", err_f
            return True, resolved, str(grp.get("name") or grp["id"]), ""

        # No explicit `source_group`: check `_butler` first, then check registered group workspaces safely.
        butler_ws = self.db.workspaces_dir / "_butler"
        if butler_ws.exists():
            ok_b, res_b, _ = self._check_file_within_root(raw_fp, butler_ws)
            if ok_b and res_b is not None:
                return True, res_b, "全局管家", ""

        p_in = pathlib.Path(raw_fp).expanduser()
        all_groups = self.db.list_groups(include_archived=True)
        if p_in.is_absolute():
            for grp in all_groups:
                folder = str(grp.get("folder_path") or "").strip()
                if not folder:
                    continue
                ok_g, res_g, _ = self._check_file_within_root(raw_fp, folder)
                if ok_g and res_g is not None:
                    return True, res_g, str(grp.get("name") or grp["id"]), ""
            return False, None, "", "出于安全隔离，仅允许发送已登记协作组目录或管家目录内的文件，已拦截工作区外路径。"

        # Relative path without `source_group`: match uniquely across active groups (then archived).
        hits: list[tuple[pathlib.Path, str]] = []
        for pool in (
            [g for g in all_groups if not g.get("archived")],
            [g for g in all_groups if g.get("archived")],
        ):
            for grp in pool:
                folder = str(grp.get("folder_path") or "").strip()
                if not folder:
                    continue
                ok_g, res_g, _ = self._check_file_within_root(raw_fp, folder)
                if ok_g and res_g is not None:
                    hits.append((res_g, str(grp.get("name") or grp["id"])))
            if hits:
                break
        if len(hits) == 1:
            return True, hits[0][0], hits[0][1], ""
        if len(hits) > 1:
            gnames = "、".join(f"「{h[1]}」" for h in hits[:4])
            return False, None, "", f"多个协作组都有同名文件（{gnames}），请补充 `sourceGroup` 指定来源协作组。"
        return False, None, "", f"未在协作组目录中找到文件「{raw_fp}」，请先用 `group-files` 确认准确路径并传入 `sourceGroup`。"

    async def send_wechat_file(
        self,
        *,
        to_user_id: str,
        file_path: str | pathlib.Path,
        caption: str = "",
        actor: str = "system",
        context_token_override: str = "",
        display_name: str = "",
    ) -> dict[str, Any]:
        conn = self._ensure_defaults()
        cfg = dict(conn.get("config") or {})
        creds = self._get_wechat_credentials()
        token = str(creds.get("bot_token") or "")
        if not token:
            return {"ok": False, "error": "微信尚未完成扫码绑定，请先在「设置中心 → Tools → 外部软件 Tools」扫码连接。"}
        ctx_map = dict(cfg.get("context_tokens") or {})
        ctx_tok = (context_token_override or "").strip() or str(ctx_map.get(to_user_id) or "").strip()
        if not ctx_tok:
            return {
                "ok": False,
                "error": "该微信对话尚无有效回复令牌（context_token），请先由对方在微信向机器人发送任意一条消息建立通道后再发送。",
            }
        base_url = self._effective_base_url(cfg, creds)
        fpath = pathlib.Path(file_path).expanduser().resolve()
        fname = (display_name or "").strip() or fpath.name
        loop = asyncio.get_running_loop()
        try:
            clean_caption = (caption or "").strip()
            if clean_caption:
                await loop.run_in_executor(
                    None,
                    lambda: self.wechat_client.send_message(
                        bot_token=token,
                        to_user_id=to_user_id,
                        text=clean_caption,
                        context_token=ctx_tok,
                        base_url=base_url,
                    ),
                )
            media_res = await loop.run_in_executor(
                None,
                lambda: self.wechat_client.send_media_file(
                    bot_token=token,
                    to_user_id=to_user_id,
                    file_path=fpath,
                    context_token=ctx_tok,
                    display_name=fname,
                    base_url=base_url,
                ),
            )
            size_s = _format_file_size(int(media_res.get("rawsize") or 0))
            kind_cn = "图片" if media_res.get("is_image") else "文件"
            note = f"[发送{kind_cn}：{fname}（{size_s}）]"
            if clean_caption:
                note = f"{note} {clean_caption[:100]}"
            self.db.add_external_audit_log(
                WECHAT_CONNECTOR_ID,
                direction="outbound",
                actor=actor,
                target=mask_identifier(to_user_id),
                summary=note[:160],
                status="ok",
            )
            self._emit_updated()
            return {"ok": True, "file_name": fname, "rawsize": media_res.get("rawsize", 0), "is_image": bool(media_res.get("is_image"))}
        except Exception as exc:
            self.db.add_external_audit_log(
                WECHAT_CONNECTOR_ID,
                direction="outbound",
                actor=actor,
                target=mask_identifier(to_user_id),
                summary=f"发送文件「{fname}」失败：{exc}",
                status="error",
            )
            self._emit_updated()
            return {"ok": False, "error": str(exc)}

    async def evaluate_agent_wechat_send(
        self,
        *,
        scope_id: str,
        actor_name: str,
        target: str,
        text: str = "",
        reason: str = "",
        file_path: str = "",
        source_group: str = "",
    ) -> dict[str, Any]:
        """Enforce group authorization, allowlist, file boundary, and owner-vs-confirmation risk gating for `wechat_send_message`."""
        clean_text = (text or "").strip()
        raw_fp = (file_path or "").strip()
        if not clean_text and not raw_fp:
            return {"mode": "blocked", "error": "微信发送内容（文字或文件）不能同时为空。"}
        if not self.is_scope_authorized(scope_id):
            err = "当前协作组尚未获得「微信（OpenClaw 官方通道）」使用授权，已拦截外发（可在设置中心 → Tools → 外部软件 Tools 中开启授权）。"
            self.db.add_external_audit_log(
                WECHAT_CONNECTOR_ID,
                direction="blocked",
                actor=actor_name,
                target=str(target or "owner"),
                summary=err,
                status="blocked",
            )
            self._emit_updated()
            return {"mode": "blocked", "error": err}

        ok_t, target_uid, target_label, is_owner = self._resolve_wechat_target(target)
        if not ok_t:
            self.db.add_external_audit_log(
                WECHAT_CONNECTOR_ID,
                direction="blocked",
                actor=actor_name,
                target=str(target or ""),
                summary=target_label,
                status="blocked",
            )
            self._emit_updated()
            return {"mode": "blocked", "error": target_label}

        resolved_file: pathlib.Path | None = None
        src_group_label = ""
        file_size = 0
        if raw_fp:
            ok_f, resolved_file, src_group_label, err_f = self.resolve_authorized_file_for_wechat(
                scope_id=scope_id,
                file_path=raw_fp,
                source_group=source_group,
            )
            if not ok_f or resolved_file is None:
                self.db.add_external_audit_log(
                    WECHAT_CONNECTOR_ID,
                    direction="blocked",
                    actor=actor_name,
                    target=target_label,
                    summary=f"拦截微信文件发送：{err_f}",
                    status="blocked",
                )
                self._emit_updated()
                return {"mode": "blocked", "error": err_f}
            file_size = resolved_file.stat().st_size

        conn = self._ensure_defaults()
        cfg = conn.get("config") or {}
        if is_owner and bool(cfg.get("direct_owner_send", True)):
            if resolved_file is not None:
                sent = await self.send_wechat_file(
                    to_user_id=target_uid,
                    file_path=resolved_file,
                    caption=clean_text,
                    actor=actor_name,
                )
                if sent.get("ok"):
                    fname = resolved_file.name
                    size_s = _format_file_size(file_size)
                    cap_s = f"（附言：{clean_text[:50]}{'…' if len(clean_text) > 50 else ''}）" if clean_text else ""
                    return {
                        "mode": "sent",
                        "target_label": target_label,
                        "file_name": fname,
                        "summary": f"已通过微信将文件「{fname}」（{size_s}）发送给 {target_label}{cap_s}",
                    }
                return {"mode": "blocked", "error": sent.get("error") or "微信文件发送失败"}

            sent = await self.send_wechat_text(to_user_id=target_uid, text=clean_text, actor=actor_name)
            if sent.get("ok"):
                return {
                    "mode": "sent",
                    "target_label": target_label,
                    "summary": f"已通过微信发送给 {target_label}：{clean_text[:80]}{'…' if len(clean_text) > 80 else ''}",
                }
            return {"mode": "blocked", "error": sent.get("error") or "发送失败"}

        card: dict[str, Any] = {
            "card_kind": "external_send_card",
            "status": "pending",
            "connector_id": WECHAT_CONNECTOR_ID,
            "connector_name": "微信（OpenClaw 官方通道）",
            "title": (
                f"待确认：通过微信发送文件给「{target_label}」"
                if resolved_file is not None
                else f"待确认：通过微信发送给「{target_label}」"
            ),
            "target_id": target_uid,
            "target_label": target_label,
            "is_owner": is_owner,
            "text": clean_text,
            "reason": (reason or "").strip(),
            "proposer": actor_name,
            "scope_id": scope_id,
        }
        if resolved_file is not None:
            card["file_path"] = str(resolved_file)
            card["file_name"] = resolved_file.name
            card["file_size"] = file_size
            card["file_size_label"] = _format_file_size(file_size)
            card["source_group"] = source_group or ""
            card["source_group_label"] = src_group_label
        summary_log = (
            f"已生成微信文件发送确认卡（{resolved_file.name} · {_format_file_size(file_size)}）"
            if resolved_file is not None
            else f"已生成微信发送确认卡（待用户核对正文后发送）：{clean_text[:90]}"
        )
        self.db.add_external_audit_log(
            WECHAT_CONNECTOR_ID,
            direction="tool_call",
            actor=actor_name,
            target=target_label,
            summary=summary_log,
            status="pending_confirm",
        )
        self._emit_updated()
        return {"mode": "needs_confirm", "card": card}

    async def execute_confirmed_wechat_send(
        self,
        card: dict[str, Any],
        *,
        edited_text: str = "",
        actor: str = "user_confirmed",
    ) -> dict[str, Any]:
        final_text = (edited_text or "").strip() if edited_text is not None else str(card.get("text") or "").strip()
        if not final_text and not card.get("file_path"):
            final_text = str(card.get("text") or "").strip()
        target_uid = str(card.get("target_id") or "").strip()
        file_path = str(card.get("file_path") or "").strip()
        if not target_uid or (not final_text and not file_path):
            return {"ok": False, "error": "缺少接收对象或发送内容"}
        if file_path:
            scope_id = str(card.get("scope_id") or "butler")
            src_grp = str(card.get("source_group") or "")
            ok_f, resolved, _, err_f = self.resolve_authorized_file_for_wechat(
                scope_id=scope_id,
                file_path=file_path,
                source_group=src_grp,
            )
            if not ok_f or resolved is None:
                return {"ok": False, "error": err_f or "待发送文件已失效或超出安全范围"}
            return await self.send_wechat_file(
                to_user_id=target_uid,
                file_path=resolved,
                caption=final_text,
                actor=actor,
                display_name=str(card.get("file_name") or resolved.name),
            )
        return await self.send_wechat_text(to_user_id=target_uid, text=final_text, actor=actor)

    async def maybe_push_owner_card_notice(
        self,
        *,
        scope_label: str,
        title: str,
        options: list[dict[str, Any]] | None = None,
        kind: str = "confirm",
    ) -> None:
        conn = self._ensure_defaults()
        cfg = conn.get("config") or {}
        creds = self._get_wechat_credentials()
        owner_uid = str(creds.get("ilink_user_id") or "")
        if not (creds.get("bot_token") and conn.get("enabled") and cfg.get("push_pending_cards", True) and owner_uid):
            return
        if not (cfg.get("context_tokens") or {}).get(owner_uid):
            return
        lines = [f"【UniTable 提醒 · {scope_label}】", f"有新事项等待处理：{title}"]
        if options:
            for idx, opt in enumerate(options[:6], 1):
                lbl = str(opt.get("label") or opt.get("title") or opt.get("id") or f"选项 {idx}")
                rec = "（推荐）" if opt.get("recommended") else ""
                lines.append(f"{idx}. {rec}{lbl}")
            lines.append("可直接回复「选 1」或「暂不」远程完成选择。")
        elif kind == "approval":
            lines.append("可直接回复「允许」或「拒绝」远程处理该审批。")
        else:
            lines.append("可直接回复「确认」或「取消」远程处理，也可回到UniTable查看详情。")
        await self.send_wechat_text(to_user_id=owner_uid, text="\n".join(lines), actor="system_push")

    # -------------------- Background Long Polling & Bidirectional Inbound Router --------------------
    def start_background_polling(self) -> None:
        self.web_tools.start_monitor()
        conn = self._ensure_defaults()
        cfg = conn.get("config") or {}
        creds = self._get_wechat_credentials()
        if not (creds.get("bot_token") and cfg.get("receive_enabled")):
            return
        if self._poll_task and not self._poll_task.done():
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return

        async def _runner() -> None:
            backoff = 2.0
            while True:
                try:
                    res = await self.poll_wechat_once()
                    if res.get("stopped"):
                        break
                    backoff = 2.0
                    await asyncio.sleep(0.4)
                except asyncio.CancelledError:
                    break
                except Exception as exc:
                    self.db.upsert_external_connector(
                        WECHAT_CONNECTOR_ID,
                        kind="wechat_ilink",
                        name="微信（OpenClaw 官方通道）",
                        config_patch={"last_error": str(exc)[:200]},
                    )
                    self.db.log_diagnostic("微信长轮询暂时异常，将自动退避重试", str(exc), level="warn")
                    self._emit_updated()
                    await asyncio.sleep(backoff)
                    backoff = min(20.0, backoff * 1.8)

        self._poll_task = asyncio.create_task(_runner())

    def stop_background_polling(self) -> None:
        self.web_tools.stop_monitor()
        if self._poll_task and not self._poll_task.done():
            self._poll_task.cancel()
        self._poll_task = None

    async def poll_wechat_once(self) -> dict[str, Any]:
        conn = self._ensure_defaults()
        cfg = dict(conn.get("config") or {})
        creds = self._get_wechat_credentials()
        token = str(creds.get("bot_token") or "")
        if not token or not cfg.get("receive_enabled"):
            return {"ok": True, "stopped": True, "processed": 0}
        base_url = self._effective_base_url(cfg, creds)
        cursor = str(cfg.get("get_updates_buf") or "")
        loop = asyncio.get_running_loop()
        try:
            data = await loop.run_in_executor(
                None,
                lambda: self.wechat_client.get_updates(
                    bot_token=token,
                    get_updates_buf=cursor,
                    base_url=base_url,
                    timeout=38.0,
                ),
            )
        except TimeoutError:
            self.db.upsert_external_connector(
                WECHAT_CONNECTOR_ID,
                kind="wechat_ilink",
                name="微信（OpenClaw 官方通道）",
                config_patch={"last_poll_at": now_iso(), "last_error": ""},
            )
            return {"ok": True, "processed": 0, "timeout": True}

        new_cursor = str(data.get("get_updates_buf") or cursor)
        self.db.upsert_external_connector(
            WECHAT_CONNECTOR_ID,
            kind="wechat_ilink",
            name="微信（OpenClaw 官方通道）",
            config_patch={"get_updates_buf": new_cursor, "last_poll_at": now_iso(), "last_error": ""},
        )
        msgs = data.get("msgs") or []
        processed = 0
        for raw_m in msgs:
            if not isinstance(raw_m, dict):
                continue
            # Only process user-originated inbound messages (`message_type == 1` or absent)
            if int(raw_m.get("message_type") or 1) != 1:
                continue
            await self.handle_inbound_wechat_message(raw_m)
            processed += 1
        return {"ok": True, "processed": processed}

    async def handle_inbound_wechat_message(self, raw_msg: dict[str, Any]) -> dict[str, Any]:
        sender_id = str(raw_msg.get("from_user_id") or "").strip()
        ctx_token = str(raw_msg.get("context_token") or "").strip()
        ext_msg_id = str(raw_msg.get("client_id") or raw_msg.get("msg_id") or f"{sender_id}:{raw_msg.get('create_time_ms','')}").strip()
        text = extract_wechat_msg_text(raw_msg)
        if not sender_id or not text:
            return {"ignored": True}
        if ext_msg_id and self.db.has_external_inbox_msg(WECHAT_CONNECTOR_ID, ext_msg_id):
            return {"duplicate": True}

        conn = self._ensure_defaults()
        cfg = dict(conn.get("config") or {})
        creds = self._get_wechat_credentials()
        owner_uid = str(creds.get("ilink_user_id") or "")

        # Persist latest `context_token` for this sender immediately so replies work reliably
        if ctx_token:
            ctx_map = dict(cfg.get("context_tokens") or {})
            ctx_map[sender_id] = ctx_token
            cfg["context_tokens"] = ctx_map
            self.db.upsert_external_connector(
                WECHAT_CONNECTOR_ID,
                kind="wechat_ilink",
                name="微信（OpenClaw 官方通道）",
                replace_config=cfg,
            )

        is_owner = bool(owner_uid and sender_id == owner_uid)
        approved_map = {str(c.get("sender_id") or ""): str(c.get("label") or "") for c in (cfg.get("approved_contacts") or [])}
        is_approved = is_owner or (sender_id in approved_map)
        sender_label = "我（已绑定本人）" if is_owner else (approved_map.get(sender_id) or mask_identifier(sender_id))

        if not is_approved:
            saved = self.db.add_external_inbox_message(
                {
                    "connector_id": WECHAT_CONNECTOR_ID,
                    "external_msg_id": ext_msg_id,
                    "sender_id": sender_id,
                    "sender_label": sender_label,
                    "context_token": ctx_token,
                    "text": text,
                    "status": "pending_approval",
                }
            )
            self.db.add_external_audit_log(
                WECHAT_CONNECTOR_ID,
                direction="blocked",
                actor=sender_label,
                target="inbound_filter",
                summary=f"拦截未批准微信联系人来信（已转入待批准列表）：{text[:80]}",
                status="pending_approval",
            )
            self._emit_updated()
            return {"status": "pending_approval", "inbox_id": saved["id"]}

        inbox_rec = self.db.add_external_inbox_message(
            {
                "connector_id": WECHAT_CONNECTOR_ID,
                "external_msg_id": ext_msg_id,
                "sender_id": sender_id,
                "sender_label": sender_label,
                "context_token": ctx_token,
                "text": text,
                "status": "received",
            }
        )
        self.db.add_external_audit_log(
            WECHAT_CONNECTOR_ID,
            direction="inbound",
            actor=sender_label,
            target=str(cfg.get("routing_mode") or "butler"),
            summary=text[:140],
            status="ok",
        )
        self._emit_updated()

        routing_mode = str(cfg.get("routing_mode") or "butler")
        if routing_mode == "inbox_only":
            return {"status": "received", "inbox_id": inbox_rec["id"], "routed": "inbox_only"}

        reply_txt, routed_label = await self._route_authorized_wechat_text(
            sender_id=sender_id,
            sender_label=sender_label,
            is_owner=is_owner,
            text=text,
            cfg=cfg,
            ctx_token=ctx_token,
        )
        if reply_txt:
            await self.send_wechat_text(
                to_user_id=sender_id,
                text=reply_txt,
                actor=routed_label,
                context_token_override=ctx_token,
            )
            self.db.update_external_inbox_message(
                inbox_rec["id"],
                {"status": "replied", "routed_target": routed_label, "reply_text": reply_txt[:500]},
            )
            self._emit_updated()
        return {"status": "replied" if reply_txt else "received", "inbox_id": inbox_rec["id"], "reply": reply_txt}

    def _set_sender_route(self, sender_id: str, mode: str, group_id: str = "") -> None:
        conn = self._ensure_defaults()
        cfg = dict(conn.get("config") or {})
        rmap = dict(cfg.get("active_route_by_sender") or {})
        rmap[sender_id] = {"mode": mode, "group_id": group_id}
        cfg["active_route_by_sender"] = rmap
        self.db.upsert_external_connector(
            WECHAT_CONNECTOR_ID,
            kind="wechat_ilink",
            name="微信（OpenClaw 官方通道）",
            replace_config=cfg,
        )

    async def _try_handle_remote_approval_or_choice(
        self, text: str, *, active_mode: str, active_group_id: str
    ) -> tuple[bool, str, str]:
        """Parse mobile approval/choice replies with global short-code targeting (`A1 选 1`, `B1 允许`) + single-pending shorthand."""
        if not self._orch:
            return False, "", ""
        raw_s = text.strip()
        short_code = ""
        cmd_s = raw_s
        if self._user_comm:
            short_code, cmd_s = self._user_comm.parse_short_code_reply(raw_s)
        else:
            m_sc = re.match(r"^\s*([A-Za-z]{1,2}\d{1,4})(?:[\s:：,，\-]+([\s\S]*))?$", raw_s)
            if m_sc:
                short_code = m_sc.group(1).upper()
                cmd_s = (m_sc.group(2) or "").strip()

        m_pick = re.match(r"^(?:选|选择|pick|choose)?\s*(\d{1,2})(?:\s+(.+))?$", cmd_s, flags=re.IGNORECASE)
        cmd_low = cmd_s.lower().strip()
        is_confirm_persistent = cmd_low in (
            "永久", "持久", "长期", "确认永久", "确认 永久", "永久允许", "长期允许", "后续持久生效", "permanent", "persistent",
        )
        is_confirm_once = cmd_low in (
            "临时", "本次", "临时允许", "本次临时允许", "确认临时", "确认 临时", "once", "temp",
        )
        is_confirm = is_confirm_once or is_confirm_persistent or cmd_low in (
            "确认", "同意", "允许", "通过", "ok", "yes", "confirm", "approve",
        )
        is_cancel = cmd_low in ("拒绝", "取消", "暂不", "不同意", "no", "cancel", "reject", "deny")

        # 0. Exact global short-code targeting (`S17-v0.1` Ch 4.3 — prevents cross-group collisions!)
        if short_code:
            notif = self.db.get_notification_by_short_code(short_code, active_only=True)
            if not notif:
                return True, f"未找到处于等待处理中的编号「{short_code}」（可能已处理完成或已过期）。", "system"

            if not (m_pick or is_confirm or is_cancel):
                # If this is a direct contact from a whitelisted ordinary member and user wrote free text, record reply into group!
                if notif.get("caller_role") in ("worker", "pm") and notif.get("group_id") and cmd_s:
                    if self._user_comm:
                        self._user_comm.record_remote_reply_audit_if_needed(
                            notif=notif, user_reply_text=cmd_s, via_channel="wechat_openclaw"
                        )
                        self._user_comm.mark_handled(short_code=short_code, handled_via="wechat_openclaw")
                    return True, f"已将你对 [{short_code}] 的回复转交给 {notif.get('caller_name','该成员')} 并同步留痕至「{notif.get('group_name','协作组')}」。", notif.get("group_name") or "协作组"
                # Otherwise echo options for that short code
                opts = notif.get("options") or []
                lines = [f"[{short_code}] {notif.get('group_name') or '全局管家'} · {notif.get('title') or ''}"]
                for i, o in enumerate(opts[:6], 1):
                    lines.append(f"{i}. {o.get('label') or o.get('title') or o.get('id')}")
                if notif.get("action_type") == "approval":
                    lines.append(f"请回复「{short_code} 允许」或「{short_code} 拒绝」。")
                elif opts:
                    lines.append(f"请回复「{short_code} 选 1」或「{short_code} 取消」。")
                else:
                    lines.append(f"请回复「{short_code} 确认」或「{short_code} 取消」。")
                return True, "\n".join(lines), notif.get("group_name") or "系统"

            ok_sc, rep_sc, scope_sc = await self._execute_targeted_notification_reply(
                notif=notif,
                raw_reply=raw_s,
                m_pick=m_pick,
                is_confirm=is_confirm,
                is_cancel=is_cancel,
            )
            if ok_sc:
                if self._user_comm:
                    self._user_comm.mark_handled(short_code=short_code, handled_via="wechat_openclaw")
                    self._user_comm.record_remote_reply_audit_if_needed(
                        notif=notif, user_reply_text=raw_s, via_channel="wechat_openclaw"
                    )
                return True, rep_sc, scope_sc
            return True, rep_sc or f"编号 [{short_code}] 对应的事项暂无法按当前指令处理，请回到UniTable查看。", scope_sc or "system"

        if not (m_pick or is_confirm or is_cancel):
            return False, "", ""

        # If multiple active short-coded notifications exist across different groups, refuse blind shorthand to prevent mis-approval!
        active_sc_notifs = self.db.list_active_short_code_notifications()
        distinct_active_groups = {str(n.get("group_id") or "butler") for n in active_sc_notifs}
        if len(distinct_active_groups) >= 2:
            lines = ["当前有多个协作组都在等待你处理，为防回复串群，请带编号回复："]
            for n in active_sc_notifs[:6]:
                lines.append(f"• [{n['short_code']}] {n.get('group_name') or '全局管家'}：{n.get('title') or ''}")
            lines.append(f"例如回复「{active_sc_notifs[0]['short_code']} {cmd_s}」。")
            return True, "\n".join(lines), "system"

        if len(active_sc_notifs) == 1:
            only_n = active_sc_notifs[0]
            ok_one, rep_one, scope_one = await self._execute_targeted_notification_reply(
                notif=only_n,
                raw_reply=raw_s,
                m_pick=m_pick,
                is_confirm=is_confirm,
                is_cancel=is_cancel,
            )
            if ok_one:
                if self._user_comm:
                    self._user_comm.mark_handled(short_code=only_n["short_code"], handled_via="wechat_openclaw")
                    self._user_comm.record_remote_reply_audit_if_needed(
                        notif=only_n, user_reply_text=raw_s, via_channel="wechat_openclaw"
                    )
                return True, rep_one, scope_one

        # Candidate groups fallback (when cards were created without a notification record)
        all_groups = [g for g in self.db.list_groups(include_archived=False)]
        ordered_groups: list[dict[str, Any]] = []
        if active_mode == "group" and active_group_id:
            g0 = next((g for g in all_groups if g["id"] == active_group_id), None)
            if g0:
                ordered_groups.append(g0)
        ordered_groups.extend(g for g in all_groups if not any(x["id"] == g["id"] for x in ordered_groups))

        # 1. Check pending command approvals if confirm/cancel
        if is_confirm or is_cancel:
            for g in ordered_groups:
                pa_list = list(g.get("pending_approvals") or [])
                if not pa_list and g.get("pending_approval"):
                    pa_list = [g["pending_approval"]]
                if pa_list:
                    req = pa_list[0]
                    self._orch.resolve_command_approval(g["id"], allow=is_confirm, approval_id=req.get("id", ""))
                    if self._user_comm and req.get("id"):
                        self._user_comm.mark_handled(ref_id=req["id"], handled_via="wechat_openclaw")
                    act_cn = "已允许执行" if is_confirm else "已拒绝执行"
                    return True, f"已远程处理「{g['name']}」的命令审批：{act_cn}（{req.get('summary') or req.get('command') or ''}）。", g["name"]

        # 2. Check pending interactive cards in groups
        for g in ordered_groups:
            msgs = self.db.list_messages(g["id"])
            pending_cards = [m for m in reversed(msgs) if isinstance(m.get("card"), dict) and m["card"].get("status") == "pending"]
            for m in pending_cards:
                c = m["card"]
                ck = c.get("card_kind", "")
                if m_pick:
                    idx = int(m_pick.group(1))
                    note = (m_pick.group(2) or "").strip()
                    opts = c.get("options") or c.get("columns") or []
                    if ck in ("choice_card", "disagree_card", "matrix_card") and 1 <= idx <= len(opts):
                        picked = opts[idx - 1]
                        oid = str(picked.get("id"))
                        lbl = str(picked.get("label") or oid)
                        if ck == "choice_card":
                            await self._orch.submit_widget_card(g["id"], m["id"], {"selected_ids": [oid], "other_text": note})
                        elif ck == "matrix_card":
                            await self._orch.submit_widget_card(g["id"], m["id"], {"selected_id": oid, "note": note})
                        else:
                            await self._orch.resolve_disagree_card(g["id"], m["id"], oid, note)
                        return True, f"已为「{g['name']}」#{m['msg_no']} 选定第 {idx} 项：{lbl}。", g["name"]
                elif is_cancel and ck in ("choice_card", "form_card", "checklist_card", "matrix_card", "rating_card", "external_send_card", "action_confirm_card"):
                    await self._orch.submit_widget_card(g["id"], m["id"], {"action": "cancel"})
                    return True, f"已取消「{g['name']}」#{m['msg_no']} 的待处理卡片。", g["name"]
                elif is_confirm and ck in ("external_send_card", "action_confirm_card"):
                    c_payload = self._build_wechat_confirm_payload(c, cmd_s)
                    await self._orch.submit_widget_card(g["id"], m["id"], c_payload)
                    return True, f"已确认执行「{g['name']}」#{m['msg_no']} 的待确认操作。", g["name"]
                elif is_confirm and ck in ("choice_card", "matrix_card"):
                    opts = c.get("options") or c.get("columns") or []
                    rec = next((o for o in opts if o.get("recommended")), opts[0] if opts else None)
                    if rec:
                        oid = str(rec.get("id"))
                        payload = {"selected_ids": [oid]} if ck == "choice_card" else {"selected_id": oid}
                        await self._orch.submit_widget_card(g["id"], m["id"], payload)
                        return True, f"已为「{g['name']}」#{m['msg_no']} 确认推荐项：{rec.get('label') or oid}。", g["name"]

        # 3. Check pending cards in Global Butler
        b_msgs = self.db.list_butler_messages()
        for bm in reversed(b_msgs):
            bc = bm.get("card")
            if not (isinstance(bc, dict) and bc.get("status") == "pending"):
                continue
            ck = bc.get("card_kind", "")
            if m_pick and ck in ("choice_card", "matrix_card"):
                idx = int(m_pick.group(1))
                note = (m_pick.group(2) or "").strip()
                opts = bc.get("options") or bc.get("columns") or []
                if 1 <= idx <= len(opts):
                    picked = opts[idx - 1]
                    oid = str(picked.get("id"))
                    lbl = str(picked.get("label") or oid)
                    payload = {"selected_ids": [oid], "other_text": note} if ck == "choice_card" else {"selected_id": oid, "note": note}
                    await self._orch.submit_butler_card_action(bm["id"], payload)
                    return True, f"已在全局管家选定第 {idx} 项：{lbl}。", "全局管家"
            if is_cancel:
                await self._orch.submit_butler_card_action(bm["id"], {"action": "cancel"})
                return True, "已取消全局管家当前待确认卡片。", "全局管家"
            if is_confirm and ck in ("butler_group_card", "pref_confirm_card", "external_send_card", "action_confirm_card"):
                c_payload = self._build_wechat_confirm_payload(bc, cmd_s)
                res_bc = await self._orch.submit_butler_card_action(bm["id"], c_payload)
                summary_bc = str(((res_bc or {}).get("message") or {}).get("card", {}).get("user_summary") or "")
                return True, (summary_bc or "已确认全局管家当前待确认卡片。"), "全局管家"

        return False, "", ""

    @staticmethod
    def _build_wechat_confirm_payload(card: dict[str, Any], raw_cmd: str) -> dict[str, Any]:
        payload: dict[str, Any] = {"action": "confirm"}
        if isinstance(card.get("permission_change_meta"), dict):
            low = str(raw_cmd or "").strip().lower()
            if any(k in low for k in ("永久", "持久", "长期", "permanent", "persistent")):
                payload["values"] = {"duration_mode": "后续持久生效"}
            elif any(k in low for k in ("临时", "本次", "once", "temp")):
                payload["values"] = {"duration_mode": "本次临时允许（任务完成后自动收回）"}
        return payload

    async def _execute_targeted_notification_reply(
        self,
        *,
        notif: dict[str, Any],
        raw_reply: str,
        m_pick: re.Match[str] | None,
        is_confirm: bool,
        is_cancel: bool,
    ) -> tuple[bool, str, str]:
        """Execute a remote decision strictly against the notification identified by its global `short_code`."""
        sc = str(notif.get("short_code") or "")
        gid = str(notif.get("group_id") or "")
        gname = str(notif.get("group_name") or "全局管家")
        ref_kind = str(notif.get("ref_kind") or "")
        ref_id = str(notif.get("ref_id") or "")

        if ref_kind == "command_approval" and gid:
            if not (is_confirm or is_cancel):
                return False, f"[{sc}] 是命令审批请求，请回复「{sc} 允许」或「{sc} 拒绝」。", gname
            res = self._orch.resolve_command_approval(gid, allow=is_confirm, approval_id=ref_id)
            if not res.get("ok"):
                return False, str(res.get("error") or "该审批已不存在"), gname
            act_cn = "已允许执行" if is_confirm else "已拒绝执行"
            return True, f"已处理 [{sc}]「{gname}」的命令审批：{act_cn}。", gname

        if ref_kind == "butler_message" and ref_id:
            bm = self.db.get_butler_message(ref_id)
            bc = (bm or {}).get("card")
            if isinstance(bc, dict) and bc.get("status") == "pending":
                ck = bc.get("card_kind", "")
                if m_pick and ck in ("choice_card", "matrix_card"):
                    idx = int(m_pick.group(1))
                    note = (m_pick.group(2) or "").strip()
                    opts = bc.get("options") or bc.get("columns") or []
                    if 1 <= idx <= len(opts):
                        picked = opts[idx - 1]
                        oid = str(picked.get("id"))
                        payload = {"selected_ids": [oid], "other_text": note} if ck == "choice_card" else {"selected_id": oid, "note": note}
                        await self._orch.submit_butler_card_action(ref_id, payload)
                        return True, f"已处理 [{sc}] 全局管家选择第 {idx} 项：{picked.get('label') or oid}。", "全局管家"
                if is_cancel:
                    await self._orch.submit_butler_card_action(ref_id, {"action": "cancel"})
                    return True, f"已取消 [{sc}] 全局管家待确认卡片。", "全局管家"
                if is_confirm:
                    c_payload = self._build_wechat_confirm_payload(bc, raw_reply)
                    res_bc = await self._orch.submit_butler_card_action(ref_id, c_payload)
                    summary_bc = str(((res_bc or {}).get("message") or {}).get("card", {}).get("user_summary") or "")
                    return True, f"已确认 [{sc}]：{summary_bc or '全局管家待确认卡片已处理'}。", "全局管家"

        if gid and ref_id:
            msg = self.db.get_message(ref_id)
            c = (msg or {}).get("card")
            if isinstance(c, dict) and c.get("status") == "pending":
                ck = c.get("card_kind", "")
                if m_pick:
                    idx = int(m_pick.group(1))
                    note = (m_pick.group(2) or "").strip()
                    opts = c.get("options") or c.get("columns") or []
                    if ck in ("choice_card", "disagree_card", "matrix_card") and 1 <= idx <= len(opts):
                        picked = opts[idx - 1]
                        oid = str(picked.get("id"))
                        lbl = str(picked.get("label") or oid)
                        if ck == "choice_card":
                            await self._orch.submit_widget_card(gid, ref_id, {"selected_ids": [oid], "other_text": note})
                        elif ck == "matrix_card":
                            await self._orch.submit_widget_card(gid, ref_id, {"selected_id": oid, "note": note})
                        else:
                            await self._orch.resolve_disagree_card(gid, ref_id, oid, note)
                        return True, f"已处理 [{sc}]「{gname}」：选定第 {idx} 项「{lbl}」。", gname
                if is_cancel:
                    await self._orch.submit_widget_card(gid, ref_id, {"action": "cancel"})
                    return True, f"已取消 [{sc}]「{gname}」的待处理卡片。", gname
                if is_confirm:
                    if ck in ("choice_card", "matrix_card"):
                        opts = c.get("options") or c.get("columns") or []
                        rec = next((o for o in opts if o.get("recommended")), opts[0] if opts else None)
                        if rec:
                            oid = str(rec.get("id"))
                            payload = {"selected_ids": [oid]} if ck == "choice_card" else {"selected_id": oid}
                            await self._orch.submit_widget_card(gid, ref_id, payload)
                            return True, f"已处理 [{sc}]「{gname}」：确认推荐项「{rec.get('label') or oid}」。", gname
                    c_payload = self._build_wechat_confirm_payload(c, raw_reply)
                    res_gc = await self._orch.submit_widget_card(gid, ref_id, c_payload)
                    summary_gc = str(((res_gc or {}).get("message") or {}).get("card", {}).get("user_summary") or "")
                    return True, f"已确认 [{sc}]「{gname}」：{summary_gc or '待处理事项已处理'}。", gname

        # Standalone `contact_user` notification (no underlying widget card; acknowledge & route to group if applicable)
        opts = notif.get("options") or []
        if m_pick and opts:
            idx = int(m_pick.group(1))
            if 1 <= idx <= len(opts):
                lbl = str(opts[idx - 1].get("label") or opts[idx - 1].get("id") or f"选项 {idx}")
                return True, f"已记录你对 [{sc}]「{gname}」的选择：第 {idx} 项「{lbl}」。", gname
        if is_confirm:
            return True, f"已记录你对 [{sc}]「{gname}」的确认。", gname
        if is_cancel:
            return True, f"已记录你取消 [{sc}]「{gname}」。", gname
        return False, "", gname

    async def _route_authorized_wechat_text(
        self,
        *,
        sender_id: str,
        sender_label: str,
        is_owner: bool,
        text: str,
        cfg: dict[str, Any],
        ctx_token: str,
    ) -> tuple[str, str]:
        if not self._orch:
            return "UniTable 协调引擎尚未就绪，请稍后再试。", "system"

        s = text.strip()
        # 1. Built-in quick remote commands (restricted to bound owner to prevent non-owner enumeration/switching)
        if s in ("/帮助", "/help", "帮助"):
            if not is_owner:
                return (
                    "UniTable 微信助手说明：\n"
                    "• 直接发送消息即可与已授权的对话对象沟通\n"
                    "• 切群、查看协作组列表与远程审批指令仅限已绑定的本人账号使用",
                    "system",
                )
            return (
                "UniTable 微信快捷指令：\n"
                "• 直接发消息：交给当前默认对话（全局管家或已切换的协作组）\n"
                "• /列表：查看活跃协作组与待处理事项\n"
                "• /切 协作组名：切换到指定协作组对话\n"
                "• /管家：切回全局管家\n"
                "• A1 选 1 / A1 允许 / A1 取消：按全局短编号精准远程处理对应协作组卡片（仅有一条待办时也可直接回 选 1 / 确认 / 拒绝）",
                "system",
            )

        if s in ("/列表", "/list"):
            if not is_owner:
                return "出于隐私与权限保护，只有已绑定的本人账号可以查看活跃协作组列表。", "system"
            groups = self.db.list_groups(include_archived=False)
            if not groups:
                return "当前没有活跃协作组，直接发消息给全局管家即可开始。", "system"
            lines = ["当前活跃协作组："]
            for idx, g in enumerate(groups[:10], 1):
                lines.append(f"{idx}. {g['name']}（{g.get('status_text') or '空闲'}）")
            lines.append("回复「/切 协作组名」可切入对应协作组。")
            return "\n".join(lines), "system"

        if s in ("/管家", "/butler"):
            if not is_owner:
                return "只有已绑定的本人账号可以切换远程对话路由。", "system"
            self._set_sender_route(sender_id, "butler", "")
            return "已切换为「全局管家」对话，直接发送需求即可。", "全局管家"

        m_sw = re.match(r"^(?:/切|/group)\s+(.+)$", s, flags=re.IGNORECASE)
        if m_sw:
            if not is_owner:
                return "只有已绑定的本人账号可以切换目标协作组。", "system"
            kw = m_sw.group(1).strip().lower()
            groups = self.db.list_groups(include_archived=False)
            hit = next((g for g in groups if kw in g["name"].lower()), None)
            if not hit:
                return f"未找到名称包含「{m_sw.group(1).strip()}」的活跃协作组，可发 /列表 查看。", "system"
            self._set_sender_route(sender_id, "group", hit["id"])
            return f"已切换到协作组「{hit['name']}」，后续消息将直接发往该组。", hit["name"]

        # Determine effective route for this sender
        routing_mode = str(cfg.get("routing_mode") or "butler")
        sender_route = (cfg.get("active_route_by_sender") or {}).get(sender_id) or {}
        eff_mode = str(sender_route.get("mode") or routing_mode) if is_owner else routing_mode
        eff_gid = str(sender_route.get("group_id") or cfg.get("target_group_id") or "") if is_owner else str(cfg.get("target_group_id") or "")

        # One-shot `@组名 内容` prefix override (owner only)
        if is_owner:
            m_at = re.match(r"^@([^\s]+)\s+([\s\S]+)$", s)
            if m_at:
                g_kw = m_at.group(1).strip().lower()
                rest = m_at.group(2).strip()
                groups = self.db.list_groups(include_archived=False)
                hit = next((g for g in groups if g_kw in g["name"].lower()), None)
                if hit:
                    eff_mode = "group"
                    eff_gid = hit["id"]
                    s = rest

        # 2. Check concise remote choice / approval replies (STRICTLY owner-only!)
        if is_owner:
            handled_act, act_reply, act_scope = await self._try_handle_remote_approval_or_choice(
                s, active_mode=eff_mode, active_group_id=eff_gid
            )
            if handled_act:
                return act_reply, act_scope

        # Best-effort typing indicator back to WeChat
        creds = self._get_wechat_credentials()
        if creds.get("bot_token") and ctx_token:
            loop = asyncio.get_running_loop()
            base_url = self._effective_base_url(cfg, creds)
            loop.run_in_executor(
                None,
                lambda: self.wechat_client.send_typing(
                    bot_token=creds["bot_token"],
                    to_user_id=sender_id,
                    context_token=ctx_token,
                    status=1,
                    base_url=base_url,
                ),
            )

        # 3. Route to target Collaboration Group
        if eff_mode == "group" and eff_gid:
            grp = self.db.get_group(eff_gid)
            if grp and not grp.get("archived"):
                prefix = "" if is_owner else f"[来自微信联系人 {sender_label}] "
                before_nos = {int(m.get("msg_no") or 0) for m in self.db.list_messages(eff_gid)}
                await self._orch.send_user_message(group_id=eff_gid, text=f"{prefix}{s}")
                # Wait briefly for a fresh non-user reply (up to 45s) so WeChat receives the actual answer
                deadline = time.time() + 45.0
                final_reply = ""
                while time.time() < deadline:
                    await asyncio.sleep(0.6)
                    cur_msgs = self.db.list_messages(eff_gid)
                    new_ai = [
                        m
                        for m in cur_msgs
                        if int(m.get("msg_no") or 0) not in before_nos
                        and m.get("sender_id") not in ("user", "system")
                        and not (m.get("exec_meta") or {}).get("active")
                        and (m.get("text") or "").strip()
                    ]
                    if new_ai:
                        latest = new_ai[-1]
                        final_reply = f"【{grp['name']} · {latest.get('sender_name','AI')}】\n{latest.get('text','').strip()}"
                        if isinstance(latest.get("card"), dict) and latest["card"].get("status") == "pending":
                            c = latest["card"]
                            opts = c.get("options") or c.get("columns") or []
                            if opts:
                                opt_lines = [f"{i}. {o.get('label') or o.get('id')}" for i, o in enumerate(opts[:5], 1)]
                                final_reply += "\n\n待选择：\n" + "\n".join(opt_lines) + "\n（回复「选 1」可远程选定）"
                        break
                    grp_now = self.db.get_group(eff_gid)
                    if grp_now and not any(m.get("state") == "running" for m in (grp_now.get("members") or [])):
                        break
                if not final_reply:
                    final_reply = f"已将消息转交协作组「{grp['name']}」处理，稍后可在UniTable查看完整进展。"
                return final_reply, grp["name"]

        # 4. Default route: Global Butler
        prefix = "" if is_owner else f"[来自微信联系人 {sender_label} 的外部来信] "
        b_msg = await self._orch.send_butler_message(f"{prefix}{s}", mode="chat", source_channel="wechat")
        reply_body = (b_msg.get("text") or "").strip() or "已收到并处理。"
        b_card = b_msg.get("card")
        if isinstance(b_card, dict) and b_card.get("status") == "pending":
            c_title = b_card.get("title") or b_card.get("group_name") or "待确认事项"
            opts = b_card.get("options") or b_card.get("columns") or []
            if opts:
                opt_lines = [f"{i}. {o.get('label') or o.get('id')}" for i, o in enumerate(opts[:5], 1)]
                reply_body += f"\n\n【{c_title}】\n" + "\n".join(opt_lines) + "\n（直接回复「选 1」或「暂不」即可处理）"
            elif isinstance(b_card.get("permission_change_meta"), dict):
                act_sum = str(b_card.get("action_summary") or "").strip()
                sum_line = f"\n{act_sum}" if act_sum else ""
                reply_body += f"\n\n【待确认：{c_title}】{sum_line}\n回复「确认」（本次临时允许，任务后自动收回）、「永久」（后续持久生效）或「取消」可远程处理。"
            else:
                reply_body += f"\n\n【待确认：{c_title}】回复「确认」或「取消」可远程处理。"
        return reply_body, "全局管家"
