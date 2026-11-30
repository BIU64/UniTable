"""Pure Python 3 Standard Library RFC 6455 WebSocket Frame Encoder/Decoder & Handshake."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import struct

WS_MAGIC_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_WS_FRAME_BYTES = 4 * 1024 * 1024  # 4 MiB hard cap on client-to-server WS frames


def compute_accept_key(sec_websocket_key: str) -> str:
    combined = (sec_websocket_key.strip() + WS_MAGIC_GUID).encode("ascii")
    sha1_hash = hashlib.sha1(combined).digest()
    return base64.b64encode(sha1_hash).decode("ascii")


def encode_ws_frame(payload: str | bytes, opcode: int = 0x1) -> bytes:
    """Encode a server-to-client WebSocket frame (unmasked per RFC 6455)."""
    data = payload.encode("utf-8") if isinstance(payload, str) else payload
    length = len(data)
    header = bytearray([0x80 | (opcode & 0x0F)])
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", length))
    return bytes(header) + data


async def read_ws_frame(reader: asyncio.StreamReader) -> tuple[int, bytes] | None:
    """Read and unmask a client-to-server WebSocket frame from an asyncio StreamReader."""
    try:
        first_two = await reader.readexactly(2)
    except (asyncio.IncompleteReadError, ConnectionError):
        return None

    b1, b2 = first_two[0], first_two[1]
    opcode = b1 & 0x0F
    masked = bool(b2 & 0x80)
    length = b2 & 0x7F

    try:
        if length == 126:
            ext = await reader.readexactly(2)
            length = struct.unpack("!H", ext)[0]
        elif length == 127:
            ext = await reader.readexactly(8)
            length = struct.unpack("!Q", ext)[0]

        if length > MAX_WS_FRAME_BYTES:
            return None

        mask_key = await reader.readexactly(4) if masked else b""
        payload = await reader.readexactly(length) if length > 0 else b""
    except (asyncio.IncompleteReadError, ConnectionError):
        return None

    if masked and payload:
        unmasked = bytearray(length)
        for i in range(length):
            unmasked[i] = payload[i] ^ mask_key[i % 4]
        payload = bytes(unmasked)

    return opcode, payload
