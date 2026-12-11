"""Phase-2 Platform Collaboration & Knowledge Tools (`S15-v0.2`):
1. Multi-File Pre-Change Safety Checkpoints & One-Click Restore (Git-independent)
2. Offline Document Extractor (.docx, .xlsx, .csv, .tsv, .pdf, .rtf, text)
3. AST-Whitelisted Deterministic Calculator & Table Column Aggregator
4. Cross-Layer Memory Search & Lightweight Note Recording (S14-aligned)
"""

from __future__ import annotations

import ast
import csv
import datetime
import io
import json
import math
import pathlib
import re
import shutil
import statistics
import subprocess
import uuid
import xml.etree.ElementTree as ET
import zipfile
import zlib
from typing import Any

from .db import now_iso
from .policy import is_within_allowed_roots

# ==============================================================================
# 1. Multi-File Named Safety Checkpoints (`workspace_snapshot`)
# ==============================================================================

_CHECKPOINT_SKIP_DIRS = {
    ".git",
    ".unitable",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
    "dist",
    "build",
    ".next",
}
_CHECKPOINT_MAX_FILES = 200
_CHECKPOINT_MAX_SINGLE_BYTES = 2 * 1024 * 1024
_CHECKPOINT_MAX_TOTAL_BYTES = 20 * 1024 * 1024


def _checkpoints_root(workspace_root: str | pathlib.Path) -> pathlib.Path:
    return pathlib.Path(workspace_root).expanduser().resolve() / ".unitable" / "checkpoints"


def create_workspace_checkpoint(
    workspace_root: str | pathlib.Path,
    label: str,
    *,
    rel_paths: list[str] | None = None,
    actor: str = "system",
) -> dict[str, Any]:
    """Create a named multi-file safety checkpoint under `.unitable/checkpoints/<id>/` (works without Git)."""
    ws_root = pathlib.Path(workspace_root).expanduser().resolve()
    if not ws_root.exists() or not ws_root.is_dir():
        raise ValueError("当前项目文件夹不存在，无法创建安全快照。")
    clean_label = (label or "").strip() or "改动前安全快照"
    ckpt_id = f"ckpt-{datetime.datetime.now().strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    ckpt_dir = _checkpoints_root(ws_root) / ckpt_id
    files_dir = ckpt_dir / "files"

    candidates: list[pathlib.Path] = []
    if rel_paths:
        for rp in rel_paths:
            rp_s = str(rp or "").strip()
            if not rp_s:
                continue
            ok, reason = is_within_allowed_roots(rp_s, ws_root)
            if not ok:
                raise ValueError(reason)
            target = (ws_root / rp_s).resolve() if not pathlib.Path(rp_s).is_absolute() else pathlib.Path(rp_s).resolve()
            if target.is_file():
                candidates.append(target)
            elif target.is_dir():
                for child in sorted(target.rglob("*")):
                    if child.is_file() and not any(p in _CHECKPOINT_SKIP_DIRS for p in child.relative_to(ws_root).parts):
                        candidates.append(child)
    else:
        for child in sorted(ws_root.rglob("*")):
            if not child.is_file():
                continue
            rel_parts = child.relative_to(ws_root).parts
            if any(p in _CHECKPOINT_SKIP_DIRS or p.startswith(".") for p in rel_parts):
                continue
            candidates.append(child)

    # Deduplicate while preserving order
    seen: set[str] = set()
    uniq_files: list[pathlib.Path] = []
    for p in candidates:
        rp = p.relative_to(ws_root).as_posix()
        if rp not in seen:
            seen.add(rp)
            uniq_files.append(p)

    files_dir.mkdir(parents=True, exist_ok=True)
    saved_entries: list[dict[str, Any]] = []
    skipped: list[str] = []
    total_bytes = 0

    for fp in uniq_files:
        rel = fp.relative_to(ws_root).as_posix()
        if len(saved_entries) >= _CHECKPOINT_MAX_FILES:
            skipped.append(f"{rel}（超出单次快照文件数上限 {_CHECKPOINT_MAX_FILES}）")
            continue
        try:
            sz = fp.stat().st_size
        except OSError:
            continue
        if sz > _CHECKPOINT_MAX_SINGLE_BYTES:
            skipped.append(f"{rel}（超过单文件 2MB 上限）")
            continue
        if total_bytes + sz > _CHECKPOINT_MAX_TOTAL_BYTES:
            skipped.append(f"{rel}（超过单次快照 20MB 总大小上限）")
            continue
        dst = files_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(fp, dst)
        total_bytes += sz
        saved_entries.append({"rel_path": rel, "size": sz})

    manifest = {
        "id": ckpt_id,
        "label": clean_label,
        "actor": actor or "system",
        "created_at": now_iso(),
        "file_count": len(saved_entries),
        "total_bytes": total_bytes,
        "files": saved_entries,
        "skipped": skipped[:20],
    }
    (ckpt_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def list_workspace_checkpoints(workspace_root: str | pathlib.Path, limit: int = 30) -> list[dict[str, Any]]:
    root = _checkpoints_root(workspace_root)
    if not root.exists():
        return []
    out: list[dict[str, Any]] = []
    for m_path in sorted(root.glob("ckpt-*/manifest.json"), reverse=True):
        try:
            obj = json.loads(m_path.read_text(encoding="utf-8"))
            if isinstance(obj, dict) and obj.get("id"):
                out.append(obj)
        except Exception:
            continue
        if len(out) >= limit:
            break
    return out


def restore_workspace_checkpoint(
    workspace_root: str | pathlib.Path,
    ckpt_id: str,
    *,
    actor: str = "user",
    create_safety_backup: bool = True,
) -> dict[str, Any]:
    ws_root = pathlib.Path(workspace_root).expanduser().resolve()
    cid = (ckpt_id or "").strip()
    if not cid or "/" in cid or "\\" in cid or ".." in cid:
        raise ValueError("快照编号格式无效。")
    ckpt_dir = (_checkpoints_root(ws_root) / cid).resolve()
    if not ckpt_dir.is_relative_to(_checkpoints_root(ws_root).resolve()):
        raise ValueError("快照路径越界。")
    m_path = ckpt_dir / "manifest.json"
    if not m_path.exists():
        raise ValueError(f"未找到编号为 {cid} 的安全快照。")

    manifest = json.loads(m_path.read_text(encoding="utf-8"))
    rel_list = [str(f.get("rel_path") or "") for f in (manifest.get("files") or []) if f.get("rel_path")]
    backup_ckpt_id = ""
    if create_safety_backup and rel_list:
        existing_rels = [rp for rp in rel_list if (ws_root / rp).exists()]
        if existing_rels:
            bk = create_workspace_checkpoint(
                ws_root,
                f"恢复前自动备份（回退至「{manifest.get('label', cid)}」前）",
                rel_paths=existing_rels,
                actor="auto_backup",
            )
            backup_ckpt_id = bk["id"]

    files_dir = ckpt_dir / "files"
    restored_files: list[str] = []
    for rp in rel_list:
        ok, reason = is_within_allowed_roots(rp, ws_root)
        if not ok:
            raise ValueError(reason)
        src = (files_dir / rp).resolve()
        if not src.is_relative_to(files_dir.resolve()) or not src.exists():
            continue
        dst = (ws_root / rp).resolve()
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        restored_files.append(rp)

    return {
        "ok": True,
        "checkpoint_id": cid,
        "label": manifest.get("label", cid),
        "restored_files": restored_files,
        "restored_count": len(restored_files),
        "backup_checkpoint_id": backup_ckpt_id,
        "actor": actor,
        "restored_at": now_iso(),
    }


# ==============================================================================
# 2. Offline Read-Only Document Extractor (.docx / .xlsx / .csv / .pdf / text)
# ==============================================================================

_DOCX_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
_XLSX_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_MAX_XML_ENTRY_BYTES = 12 * 1024 * 1024  # 12 MB uncompressed XML guard against zip-bombs


def _read_safe_zip_xml(zf: zipfile.ZipFile, member_name: str) -> ET.Element:
    info = zf.getinfo(member_name)
    if info.file_size > _MAX_XML_ENTRY_BYTES:
        raise ValueError(f"文档内部 XML 体积超过安全上限（{_MAX_XML_ENTRY_BYTES // (1024 * 1024)} MB），已拒绝解析。")
    raw = zf.read(member_name)
    if len(raw) > _MAX_XML_ENTRY_BYTES:
        raise ValueError(f"文档内部 XML 解压后超过安全上限（{_MAX_XML_ENTRY_BYTES // (1024 * 1024)} MB），已拒绝解析。")
    if b"<!DOCTYPE" in raw[:4096].upper() or b"<!ENTITY" in raw[:4096].upper():
        raise ValueError("文档 XML 包含受限实体声明（DOCTYPE/ENTITY），已拒绝解析。")
    return ET.fromstring(raw)


def _col_letters_to_idx(col_ref: str) -> int:
    idx = 0
    for ch in col_ref.upper():
        if "A" <= ch <= "Z":
            idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return max(0, idx - 1)


def _extract_docx(path: pathlib.Path, max_chars: int = 16000) -> dict[str, Any]:
    with zipfile.ZipFile(path, "r") as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("不是有效的 .docx 文件（缺少 word/document.xml）。")
        root = _read_safe_zip_xml(zf, "word/document.xml")
    body = root.find("w:body", _DOCX_NS)
    blocks: list[str] = []
    para_count = 0
    table_count = 0
    if body is not None:
        for child in list(body):
            tag = child.tag.rsplit("}", 1)[-1]
            if tag == "p":
                txt = "".join(t.text or "" for t in child.findall(".//w:t", _DOCX_NS)).strip()
                if txt:
                    para_count += 1
                    blocks.append(txt)
            elif tag == "tbl":
                table_count += 1
                rows_md: list[list[str]] = []
                for tr in child.findall("w:tr", _DOCX_NS):
                    cells: list[str] = []
                    for tc in tr.findall("w:tc", _DOCX_NS):
                        c_txt = " ".join(
                            "".join(t.text or "" for t in p.findall(".//w:t", _DOCX_NS)).strip()
                            for p in tc.findall(".//w:p", _DOCX_NS)
                        ).strip()
                        cells.append(c_txt.replace("|", "\\|"))
                    if cells:
                        rows_md.append(cells)
                if rows_md:
                    cols = max(len(r) for r in rows_md)
                    norm = [r + [""] * (cols - len(r)) for r in rows_md]
                    md_lines = [
                        "| " + " | ".join(norm[0]) + " |",
                        "| " + " | ".join(["---"] * cols) + " |",
                    ]
                    for r in norm[1:]:
                        md_lines.append("| " + " | ".join(r) + " |")
                    blocks.append("\n".join(md_lines))
    full_text = "\n\n".join(blocks)
    truncated = len(full_text) > max_chars
    return {
        "kind": "docx",
        "paragraphs": para_count,
        "tables": table_count,
        "truncated": truncated,
        "text": full_text[:max_chars],
    }


def _read_xlsx_sheets(path: pathlib.Path) -> tuple[list[str], dict[str, list[list[str]]]]:
    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            s_root = _read_safe_zip_xml(zf, "xl/sharedStrings.xml")
            for si in s_root.findall("m:si", _XLSX_NS):
                shared.append("".join(t.text or "" for t in si.findall(".//m:t", _XLSX_NS)))

        rel_map: dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names:
            r_root = _read_safe_zip_xml(zf, "xl/_rels/workbook.xml.rels")
            for rel in list(r_root):
                rid = rel.attrib.get("Id", "")
                tgt = rel.attrib.get("Target", "").lstrip("/")
                if rid and tgt:
                    rel_map[rid] = tgt if tgt.startswith("xl/") else f"xl/{tgt}"

        sheet_pairs: list[tuple[str, str]] = []
        if "xl/workbook.xml" in names:
            wb_root = _read_safe_zip_xml(zf, "xl/workbook.xml")
            for sh in wb_root.findall(".//m:sheet", _XLSX_NS):
                sname = sh.attrib.get("name") or "Sheet"
                rid = ""
                for k, v in sh.attrib.items():
                    if k.endswith("}id") or k == "r:id":
                        rid = v
                        break
                target_xml = rel_map.get(rid, "")
                if target_xml and target_xml in names:
                    sheet_pairs.append((sname, target_xml))
        if not sheet_pairs:
            for idx, nm in enumerate(sorted(n for n in names if re.match(r"^xl/worksheets/sheet\d+\.xml$", n)), 1):
                sheet_pairs.append((f"Sheet{idx}", nm))

        sheet_order: list[str] = []
        sheets_data: dict[str, list[list[str]]] = {}
        for sname, xml_path in sheet_pairs:
            sheet_order.append(sname)
            sh_root = _read_safe_zip_xml(zf, xml_path)
            rows_out: list[list[str]] = []
            for row_el in sh_root.findall(".//m:sheetData/m:row", _XLSX_NS):
                row_vals: dict[int, str] = {}
                max_c = -1
                seq_col = 0
                for c_el in row_el.findall("m:c", _XLSX_NS):
                    ref = c_el.attrib.get("r", "")
                    m_col = re.match(r"^([A-Za-z]+)", ref)
                    c_idx = _col_letters_to_idx(m_col.group(1)) if m_col else seq_col
                    seq_col = c_idx + 1
                    c_type = c_el.attrib.get("t", "")
                    val = ""
                    if c_type == "s":
                        v_el = c_el.find("m:v", _XLSX_NS)
                        if v_el is not None and v_el.text and v_el.text.isdigit():
                            si_i = int(v_el.text)
                            val = shared[si_i] if 0 <= si_i < len(shared) else ""
                    elif c_type == "inlineStr":
                        val = "".join(t.text or "" for t in c_el.findall(".//m:t", _XLSX_NS))
                    else:
                        v_el = c_el.find("m:v", _XLSX_NS)
                        if v_el is not None and v_el.text is not None:
                            val = v_el.text
                    row_vals[c_idx] = val.strip()
                    if c_idx > max_c:
                        max_c = c_idx
                if max_c >= 0:
                    rows_out.append([row_vals.get(i, "") for i in range(max_c + 1)])
            sheets_data[sname] = rows_out
    return sheet_order, sheets_data


def _rows_to_markdown_table(rows: list[list[str]], start: int = 0, limit: int = 60) -> tuple[str, bool]:
    if not rows:
        return "（空表格）", False
    header = rows[0]
    body = rows[1:]
    sliced = body[start : start + limit]
    cols = max([len(header)] + [len(r) for r in sliced]) if (header or sliced) else 0
    if cols == 0:
        return "（空表格）", False
    hdr = [(header[i] if i < len(header) else f"列{i+1}").replace("|", "\\|") for i in range(cols)]
    lines = [
        "| " + " | ".join(hdr) + " |",
        "| " + " | ".join(["---"] * cols) + " |",
    ]
    for r in sliced:
        cells = [(r[i] if i < len(r) else "").replace("|", "\\|") for i in range(cols)]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines), (start + limit) < len(body)


def _extract_pdf_stdlib(path: pathlib.Path, max_chars: int = 16000) -> dict[str, Any]:
    if shutil.which("pdftotext"):
        proc = subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, text=True, timeout=15)
        if proc.returncode == 0 and proc.stdout.strip():
            txt = proc.stdout.strip()
            return {"kind": "pdf", "engine": "pdftotext", "truncated": len(txt) > max_chars, "text": txt[:max_chars]}

    raw = path.read_bytes()
    streams: list[bytes] = []
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", raw, flags=re.DOTALL):
        chunk = m.group(1)
        try:
            streams.append(zlib.decompress(chunk))
        except Exception:
            streams.append(chunk)
    if not streams:
        streams = [raw]

    def _unescape_pdf_str(b: bytes) -> str:
        out = bytearray()
        i = 0
        n = len(b)
        while i < n:
            if b[i] == 92 and i + 1 < n:  # backslash
                nxt = b[i + 1]
                esc_map = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12}
                if nxt in esc_map:
                    out.append(esc_map[nxt])
                    i += 2
                    continue
                if nxt in (40, 41, 92):
                    out.append(nxt)
                    i += 2
                    continue
            out.append(b[i])
            i += 1
        try:
            return out.decode("utf-8")
        except Exception:
            return out.decode("latin-1", errors="replace")

    extracted_parts: list[str] = []
    for st in streams:
        for bt in re.finditer(rb"BT\b(.*?)\bET", st, flags=re.DOTALL):
            blk = bt.group(1)
            segs: list[str] = []
            for tm in re.finditer(rb"\(((?:\\.|[^\\()])*)\)\s*Tj|\[(.*?)\]\s*TJ", blk, flags=re.DOTALL):
                if tm.group(1) is not None:
                    segs.append(_unescape_pdf_str(tm.group(1)))
                elif tm.group(2) is not None:
                    inner = tm.group(2)
                    for sm in re.finditer(rb"\(((?:\\.|[^\\()])*)\)", inner):
                        segs.append(_unescape_pdf_str(sm.group(1)))
            line = "".join(segs).strip()
            if line:
                extracted_parts.append(line)

    full = "\n".join(extracted_parts).strip()
    if not full:
        return {
            "kind": "pdf",
            "engine": "stdlib",
            "truncated": False,
            "text": "（未从此 PDF 中提取到可选中文本层；该文件可能是扫描图片型 PDF 或使用了自定义加密字体，建议转为截图或安装 pdftotext 后解析。）",
        }
    return {"kind": "pdf", "engine": "stdlib", "truncated": len(full) > max_chars, "text": full[:max_chars]}


_RTF_SKIP_GROUPS = {
    "fonttbl",
    "colortbl",
    "stylesheet",
    "info",
    "pict",
    "object",
    "header",
    "footer",
    "headerl",
    "headerr",
    "headerf",
    "footerl",
    "footerr",
    "footerf",
    "listtable",
    "listoverridetable",
    "revtbl",
    "themedata",
    "colorschememapping",
    "datastore",
    "xmlnstbl",
}


def _extract_rtf_stdlib(path: pathlib.Path, max_chars: int = 16000) -> dict[str, Any]:
    """Cross-platform pure-Python RTF text extractor (works on Linux & Windows without macOS `textutil`)."""
    raw = path.read_text(encoding="latin-1", errors="replace")
    out: list[str] = []
    stack: list[tuple[int, bool]] = []  # (uc_skip_count, ignorable)
    uc_skip = 1
    ignorable = False
    skip_chars = 0
    i = 0
    n = len(raw)

    while i < n:
        ch = raw[i]
        if ch == "{":
            stack.append((uc_skip, ignorable))
            i += 1
            continue
        if ch == "}":
            if stack:
                uc_skip, ignorable = stack.pop()
            i += 1
            continue
        if ch in ("\r", "\n"):
            i += 1
            continue
        if ch == "\\":
            i += 1
            if i >= n:
                break
            nxt = raw[i]
            if nxt in ("\\", "{", "}"):
                if not ignorable:
                    if skip_chars > 0:
                        skip_chars -= 1
                    else:
                        out.append(nxt)
                i += 1
                continue
            if nxt == "*":
                ignorable = True
                i += 1
                continue
            if nxt == "~":
                if not ignorable:
                    out.append(" ")
                i += 1
                continue
            if nxt in ("-", "_"):
                if not ignorable:
                    out.append("-")
                i += 1
                continue
            if nxt == "'":
                hex_part = raw[i + 1 : i + 3]
                if len(hex_part) == 2 and re.match(r"^[0-9a-fA-F]{2}$", hex_part):
                    if not ignorable:
                        if skip_chars > 0:
                            skip_chars -= 1
                        else:
                            out.append(bytes([int(hex_part, 16)]).decode("cp1252", errors="replace"))
                    i += 3
                    continue
                i += 1
                continue
            # Control word
            m_word = re.match(r"([a-zA-Z]+)(-?\d+)? ?", raw[i:])
            if m_word:
                word = m_word.group(1).lower()
                arg = m_word.group(2)
                i += len(m_word.group(0))
                if word in _RTF_SKIP_GROUPS:
                    ignorable = True
                elif word == "uc" and arg is not None:
                    uc_skip = max(0, int(arg))
                elif word == "u" and arg is not None:
                    if not ignorable:
                        code_val = int(arg)
                        if code_val < 0:
                            code_val += 65536
                        if 0 <= code_val <= 0x10FFFF:
                            out.append(chr(code_val))
                    skip_chars = uc_skip
                elif not ignorable:
                    if word in ("par", "line"):
                        out.append("\n")
                    elif word == "tab":
                        out.append("\t")
                    elif word in ("emdash", "endash"):
                        out.append("—")
                    elif word in ("lquote", "rquote"):
                        out.append("'")
                    elif word in ("ldblquote", "rdblquote"):
                        out.append('"')
                continue
            i += 1
            continue

        if not ignorable:
            if skip_chars > 0:
                skip_chars -= 1
            else:
                out.append(ch)
        i += 1

    text = re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()
    return {
        "kind": "rtf",
        "engine": "stdlib",
        "truncated": len(text) > max_chars,
        "text": text[:max_chars],
    }


def extract_workspace_document(
    workspace_root: str | pathlib.Path,
    rel_path: str,
    *,
    sheet: str = "",
    start: int = 0,
    limit: int = 80,
    max_chars: int = 16000,
) -> dict[str, Any]:
    """Safely extract readable text/tables from workspace `.docx`, `.xlsx`, `.csv`, `.tsv`, `.pdf`, `.rtf`, or text files."""
    ws_root = pathlib.Path(workspace_root).expanduser().resolve()
    ok, reason = is_within_allowed_roots(rel_path, ws_root)
    if not ok:
        raise ValueError(reason)
    target = (ws_root / rel_path).resolve() if not pathlib.Path(rel_path).is_absolute() else pathlib.Path(rel_path).resolve()
    if not target.exists() or not target.is_file():
        raise ValueError(f"未找到目标文件：{rel_path}")

    ext = target.suffix.lower()
    rel_clean = target.relative_to(ws_root).as_posix()
    start_i = max(0, int(start or 0))
    limit_i = max(1, min(300, int(limit or 80)))

    if ext == ".docx":
        info = _extract_docx(target, max_chars=max_chars)
        return {"ok": True, "rel_path": rel_clean, **info}

    if ext == ".xlsx":
        sheet_names, sheets = _read_xlsx_sheets(target)
        chosen = sheet if (sheet and sheet in sheets) else (sheet_names[0] if sheet_names else "")
        rows = sheets.get(chosen, [])
        md, trunc = _rows_to_markdown_table(rows, start=start_i, limit=limit_i)
        return {
            "ok": True,
            "rel_path": rel_clean,
            "kind": "xlsx",
            "sheets": sheet_names,
            "active_sheet": chosen,
            "total_rows": max(0, len(rows) - 1),
            "truncated": trunc,
            "text": md[:max_chars],
        }

    if ext in (".csv", ".tsv"):
        delim = "\t" if ext == ".tsv" else ","
        raw_txt = target.read_text(encoding="utf-8-sig", errors="replace")
        rows = list(csv.reader(io.StringIO(raw_txt), delimiter=delim))
        md, trunc = _rows_to_markdown_table(rows, start=start_i, limit=limit_i)
        return {
            "ok": True,
            "rel_path": rel_clean,
            "kind": ext.lstrip("."),
            "total_rows": max(0, len(rows) - 1),
            "truncated": trunc,
            "text": md[:max_chars],
        }

    if ext == ".pdf":
        info = _extract_pdf_stdlib(target, max_chars=max_chars)
        return {"ok": True, "rel_path": rel_clean, **info}

    if ext in (".doc", ".rtf"):
        if shutil.which("textutil"):
            proc = subprocess.run(["textutil", "-convert", "txt", "-stdout", str(target)], capture_output=True, text=True, timeout=15)
            if proc.returncode == 0:
                txt = proc.stdout.strip()
                return {"ok": True, "rel_path": rel_clean, "kind": ext.lstrip("."), "truncated": len(txt) > max_chars, "text": txt[:max_chars]}
        if ext == ".rtf":
            info = _extract_rtf_stdlib(target, max_chars=max_chars)
            return {"ok": True, "rel_path": rel_clean, **info}
        return {
            "ok": True,
            "rel_path": rel_clean,
            "kind": "doc",
            "truncated": False,
            "text": "（当前系统未提供旧版二进制 .doc 转换器；建议先另存为 .docx 后再解析。）",
        }

    # Default text/markdown/json/code line slice
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    sliced = lines[start_i : start_i + limit_i]
    joined = "\n".join(f"{start_i + i + 1}: {ln}" for i, ln in enumerate(sliced))
    return {
        "ok": True,
        "rel_path": rel_clean,
        "kind": "text",
        "total_lines": len(lines),
        "truncated": (start_i + limit_i) < len(lines) or len(joined) > max_chars,
        "text": joined[:max_chars],
    }


# ==============================================================================
# 3. AST-Whitelisted Deterministic Calculator & Table Column Summarizer
# ==============================================================================

def _flatten_nums(args: tuple[Any, ...]) -> list[float]:
    nums: list[float] = []
    for a in args:
        if isinstance(a, (list, tuple)):
            for x in a:
                nums.append(float(x))
        else:
            nums.append(float(a))
    return nums


def _calc_days_between(d1: str, d2: str) -> int:
    dt1 = datetime.date.fromisoformat(str(d1).strip()[:10])
    dt2 = datetime.date.fromisoformat(str(d2).strip()[:10])
    return (dt2 - dt1).days


_SAFE_CALC_FUNCS: dict[str, Any] = {
    "round": lambda x, n=0: round(float(x), int(n)),
    "abs": lambda x: abs(float(x)),
    "min": lambda *a: min(_flatten_nums(a)),
    "max": lambda *a: max(_flatten_nums(a)),
    "sum": lambda *a: sum(_flatten_nums(a)),
    "avg": lambda *a: statistics.mean(_flatten_nums(a)),
    "mean": lambda *a: statistics.mean(_flatten_nums(a)),
    "median": lambda *a: statistics.median(_flatten_nums(a)),
    "pct": lambda part, whole, n=2: round((float(part) / float(whole)) * 100.0, int(n)),
    "pct_change": lambda old, new, n=2: round(((float(new) - float(old)) / float(old)) * 100.0, int(n)),
    "ceil": lambda x: math.ceil(float(x)),
    "floor": lambda x: math.floor(float(x)),
    "sqrt": lambda x: math.sqrt(float(x)),
    "days_between": _calc_days_between,
}


def safe_evaluate_calc(expr: str) -> dict[str, Any]:
    """Evaluate an arithmetic/statistical/date expression strictly via AST whitelist (no exec/eval/imports)."""
    clean = (expr or "").strip()
    if not clean:
        raise ValueError("计算表达式不能为空。")
    if len(clean) > 500:
        raise ValueError("计算表达式过长（上限 500 字符）。")
    try:
        tree = ast.parse(clean, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"计算表达式语法有误：{exc.msg}") from exc

    pow_depth = 0

    def _eval(node: ast.AST, depth: int = 0) -> Any:
        nonlocal pow_depth
        if depth > 24:
            raise ValueError("表达式嵌套层数超限。")
        if isinstance(node, ast.Expression):
            return _eval(node.body, depth + 1)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float, str)) and not isinstance(node.value, bool):
                return node.value
            raise ValueError("表达式仅允许数字或日期字符串常量。")
        if isinstance(node, (ast.List, ast.Tuple)):
            return [_eval(elt, depth + 1) for elt in node.elts]
        if isinstance(node, ast.UnaryOp):
            v = _eval(node.operand, depth + 1)
            if isinstance(node.op, ast.UAdd):
                return +v
            if isinstance(node.op, ast.USub):
                return -v
            raise ValueError("不支持的一元运算符。")
        if isinstance(node, ast.BinOp):
            if isinstance(node.op, ast.Pow):
                pow_depth += 1
                if pow_depth > 2:
                    raise ValueError("出于安全限制，不允许超过 2 层的嵌套乘方运算。")
            try:
                left = _eval(node.left, depth + 1)
                right = _eval(node.right, depth + 1)
            finally:
                if isinstance(node.op, ast.Pow):
                    pow_depth -= 1
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return left / right
            if isinstance(node.op, ast.FloorDiv):
                return left // right
            if isinstance(node.op, ast.Mod):
                return left % right
            if isinstance(node.op, ast.Pow):
                l_f = float(left)
                r_f = float(right)
                if abs(r_f) > 100 or (abs(l_f) > 1.0 and abs(r_f) * math.log10(max(2.0, abs(l_f))) > 100.0):
                    raise ValueError("乘方结果过大，超出安全计算范围。")
                return left**right
            raise ValueError("不支持的二元运算符。")
        if isinstance(node, ast.Call):
            if not isinstance(node.func, ast.Name) or node.func.id not in _SAFE_CALC_FUNCS:
                bad_name = getattr(node.func, "id", type(node.func).__name__)
                raise ValueError(f"不允许调用非白名单函数：{bad_name}")
            if node.keywords:
                raise ValueError("安全计算函数请使用位置参数，不支持关键字参数。")
            fn = _SAFE_CALC_FUNCS[node.func.id]
            args = tuple(_eval(a, depth + 1) for a in node.args)
            return fn(*args)
        raise ValueError(f"出于安全限制，表达式中禁止使用 {type(node).__name__} 语法。")

    val = _eval(tree)
    if isinstance(val, float) and val.is_integer() and abs(val) < 1e15:
        formatted = str(int(val))
    elif isinstance(val, float):
        formatted = f"{val:.10g}"
    else:
        formatted = str(val)
    return {"ok": True, "expr": clean, "value": val, "formatted": formatted}


def summarize_table_column(
    workspace_root: str | pathlib.Path,
    rel_path: str,
    column: str,
    *,
    sheet: str = "",
) -> dict[str, Any]:
    """Deterministically compute count/sum/avg/median/min/max on a numeric column in a local .csv/.tsv/.xlsx file."""
    ws_root = pathlib.Path(workspace_root).expanduser().resolve()
    ok, reason = is_within_allowed_roots(rel_path, ws_root)
    if not ok:
        raise ValueError(reason)
    target = (ws_root / rel_path).resolve() if not pathlib.Path(rel_path).is_absolute() else pathlib.Path(rel_path).resolve()
    if not target.exists() or not target.is_file():
        raise ValueError(f"未找到表格文件：{rel_path}")

    ext = target.suffix.lower()
    if ext in (".csv", ".tsv"):
        delim = "\t" if ext == ".tsv" else ","
        rows = list(csv.reader(io.StringIO(target.read_text(encoding="utf-8-sig", errors="replace")), delimiter=delim))
    elif ext == ".xlsx":
        sheet_names, sheets = _read_xlsx_sheets(target)
        chosen = sheet if (sheet and sheet in sheets) else (sheet_names[0] if sheet_names else "")
        rows = sheets.get(chosen, [])
    else:
        raise ValueError("列汇总工具仅支持 .csv、.tsv 或 .xlsx 文件。")

    if len(rows) < 2:
        raise ValueError("表格数据不足（至少需要表头和 1 行数据）。")

    header = [str(c or "").strip() for c in rows[0]]
    col_key = (column or "").strip()
    col_idx = -1
    if col_key in header:
        col_idx = header.index(col_key)
    elif col_key.isdigit():
        idx_try = int(col_key) - 1
        if 0 <= idx_try < len(header):
            col_idx = idx_try
    if col_idx < 0:
        raise ValueError(f"未找到列名「{col_key}」，可选表头：{', '.join(header)}")

    nums: list[float] = []
    skipped = 0
    for r in rows[1:]:
        raw_v = str(r[col_idx] if col_idx < len(r) else "").strip().replace(",", "").replace("¥", "").replace("$", "")
        if not raw_v:
            skipped += 1
            continue
        is_pct = raw_v.endswith("%")
        num_s = raw_v[:-1] if is_pct else raw_v
        try:
            nums.append(float(num_s))
        except ValueError:
            skipped += 1

    if not nums:
        raise ValueError(f"列「{header[col_idx]}」中未解析到有效数值。")

    return {
        "ok": True,
        "rel_path": target.relative_to(ws_root).as_posix(),
        "column": header[col_idx],
        "count": len(nums),
        "skipped": skipped,
        "sum": round(sum(nums), 6),
        "avg": round(statistics.mean(nums), 6),
        "median": round(statistics.median(nums), 6),
        "min": min(nums),
        "max": max(nums),
    }


# ==============================================================================
# 4. Cross-Layer Memory Search & Lightweight Note Recording (S14-Aligned)
# ==============================================================================

def search_layered_memory(
    *,
    db: Any,
    workspace_root: str | pathlib.Path,
    group_id: str,
    query: str,
    scope: str = "all",
    limit: int = 15,
) -> dict[str, Any]:
    """Search global 5-section user profile, current project `.unitable/wiki/`, and group consensus/history (`S14-v0.2`).

    Provides objective validity status, update timestamps, and hit counts without rigid weighted scoring formulas.
    """
    from .memory_engine import ProjectWikiStore, normalize_global_profile_sections

    q = (query or "").strip().lower()
    if not q:
        raise ValueError("检索关键词不能为空。")
    sc = (scope or "all").strip().lower()
    max_n = max(1, min(50, int(limit or 15)))
    hits: list[dict[str, Any]] = []

    if sc in ("all", "global") and db is not None:
        prefs = db.get_current_preferences() or {}
        sec = normalize_global_profile_sections(prefs)
        pref_updated = str(prefs.get("created_at") or "")
        for idx, item in enumerate(sec.get("forbidden_rules") or [], 1):
            r_txt = str(item.get("text") or "")
            if q in r_txt.lower():
                hits.append(
                    {
                        "layer": "global_rule",
                        "tier": 1,
                        "status": "现行有效",
                        "updated_at": pref_updated,
                        "source": f"禁止事项红线 #{idx}",
                        "snippet": r_txt[:220],
                    }
                )
        for idx, dl in enumerate(sec.get("dislikes") or [], 1):
            if q in str(dl).lower():
                hits.append(
                    {
                        "layer": "global_dislike",
                        "tier": 2,
                        "status": "现行有效",
                        "updated_at": pref_updated,
                        "source": f"排斥与厌恶清单 #{idx}",
                        "snippet": str(dl)[:220],
                    }
                )
        for idx, hb in enumerate(sec.get("work_habits") or [], 1):
            if q in str(hb).lower():
                hits.append(
                    {
                        "layer": "global_habit",
                        "tier": 2,
                        "status": "现行有效",
                        "updated_at": pref_updated,
                        "source": f"做事习惯 #{idx}",
                        "snippet": str(hb)[:220],
                    }
                )
        if q in str(prefs.get("summary_text") or "").lower():
            hits.append(
                {
                    "layer": "global_summary",
                    "tier": 2,
                    "status": "现行有效",
                    "updated_at": pref_updated,
                    "source": "个人偏好摘要",
                    "snippet": str(prefs.get("summary_text") or "")[:240],
                }
            )
        for tp in sec.get("specialty_topics") or []:
            title = str(tp.get("title") or "")
            content = str(tp.get("content") or "")
            if q in title.lower() or q in content.lower():
                hits.append(
                    {
                        "layer": "global_topic",
                        "tier": 3,
                        "status": "现行有效",
                        "updated_at": pref_updated,
                        "source": f"个人偏好主题：{title}",
                        "snippet": content[:240],
                    }
                )

    if sc in ("all", "project") and workspace_root:
        ws_root = pathlib.Path(workspace_root).expanduser().resolve()
        wiki_dir = ws_root / ".unitable" / "wiki"
        if wiki_dir.exists():
            store = ProjectWikiStore(ws_root)
            cstate = store.load_cursor_state()
            hit_stats = dict(cstate.get("hit_stats") or {})
            touched_stats = False
            for fp in sorted(wiki_dir.rglob("*.md")):
                rel_wiki = fp.relative_to(wiki_dir).as_posix()
                if rel_wiki.startswith(".snapshots/"):
                    continue
                try:
                    mtime_iso = datetime.datetime.fromtimestamp(fp.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
                    matched_in_file = False
                    for lno, ln in enumerate(fp.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                        if q in ln.lower():
                            matched_in_file = True
                            st_match = re.search(r"\[状态:\s*([^\]]+)\]", ln)
                            val_status = st_match.group(1).strip() if st_match else "现行有效"
                            rec_stat = dict(hit_stats.get(rel_wiki) or {"hit_count": 0})
                            hits.append(
                                {
                                    "layer": "project_wiki",
                                    "tier": 2 if rel_wiki == "INDEX.md" else 3,
                                    "status": val_status,
                                    "updated_at": mtime_iso,
                                    "hit_count": int(rec_stat.get("hit_count") or 0) + 1,
                                    "source": f"{fp.relative_to(ws_root).as_posix()}:{lno}",
                                    "snippet": ln.strip()[:220],
                                }
                            )
                            if len(hits) >= max_n * 2:
                                break
                    if matched_in_file:
                        rec_stat = dict(hit_stats.get(rel_wiki) or {"hit_count": 0})
                        rec_stat["hit_count"] = int(rec_stat.get("hit_count") or 0) + 1
                        rec_stat["last_hit_at"] = now_iso()
                        hit_stats[rel_wiki] = rec_stat
                        touched_stats = True
                except Exception:
                    continue
            if touched_stats:
                cstate["hit_stats"] = hit_stats
                store.save_cursor_state(cstate)

        if db is not None and group_id:
            grp = db.get_group(group_id)
            if grp:
                for idx, cons in enumerate(grp.get("consensus") or [], 1):
                    if q in str(cons).lower():
                        hits.append(
                            {
                                "layer": "group_consensus",
                                "tier": 2,
                                "status": "本组当前有效",
                                "source": f"本组共识 #{idx}",
                                "snippet": str(cons)[:220],
                            }
                        )
                for m in reversed(db.list_messages(group_id)):
                    txt = str(m.get("text") or "")
                    if q in txt.lower():
                        hits.append(
                            {
                                "layer": "group_chat",
                                "tier": 3,
                                "status": "原始对话记录",
                                "updated_at": str(m.get("time_str") or ""),
                                "source": f"本组消息 #{m.get('msg_no', '')}（{m.get('sender_name', '')}）",
                                "snippet": txt.replace("\n", " ")[:220],
                            }
                        )
                        if len(hits) >= max_n * 2:
                            break

    return {"ok": True, "query": query, "scope": sc, "hits": hits[:max_n]}


def record_memory_note(
    *,
    db: Any,
    workspace_root: str | pathlib.Path,
    group_id: str,
    scope: str,
    category: str,
    text: str,
    msg_no: int = 0,
    actor: str = "",
) -> dict[str, Any]:
    """Append an optional spotlight observation to pending inbox without overwriting locked global rules (`S14-v0.2`)."""
    from .memory_engine import ensure_unitable_gitignore, is_ephemeral_task_constraint, sanitize_objective_profile_text

    clean_text = sanitize_objective_profile_text((text or "").strip())
    if not clean_text:
        raise ValueError("记忆笔记内容不能为空。")
    sc = (scope or "project").strip().lower()
    if sc not in ("global", "project"):
        raise ValueError("scope 仅支持 global 或 project。")
    cat = (category or "note").strip() or "note"
    if is_ephemeral_task_constraint(clean_text):
        return {
            "ok": True,
            "scope": "ephemeral_skipped",
            "skipped": True,
            "reason": "检测到属于单次临时任务限制，仅保留在本协作组内，不写入跨组项目百科或全局档案。",
        }
    nid = f"mem-{uuid.uuid4().hex[:8]}"
    now = now_iso()

    if sc == "global":
        if db is None:
            raise ValueError("缺少数据库连接，无法写入全局待整理收件箱。")
        cur_pref = db.get_current_preferences() or {}
        notes = list(cur_pref.get("pending_notes") or [])
        entry = {
            "id": nid,
            "category": cat,
            "text": clean_text[:280],
            "source": f"{actor or '成员'}（协作组 {group_id or '全局管家'} #{msg_no}）" if msg_no else f"{actor or '成员'}投递",
            "created_at": now,
        }
        notes.append(entry)
        db.update_pending_preference_notes(notes)
        return {"ok": True, "scope": "global", "note": entry, "destination": "全局画像待整理队列（经你确认后写入）"}

    if not workspace_root:
        raise ValueError("缺少项目目录路径，无法写入项目百科待整理收件箱。")
    ws_root = pathlib.Path(workspace_root).expanduser().resolve()
    ensure_unitable_gitignore(ws_root)
    inbox_path = ws_root / ".unitable" / "wiki" / "inbox" / "project_notes.jsonl"
    inbox_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "id": nid,
        "created_at": now,
        "group_id": str(group_id or ""),
        "msg_no": int(msg_no or 0),
        "category": cat,
        "actor": actor or "",
        "text": clean_text[:320],
        "status": "pending",
    }
    with inbox_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return {"ok": True, "scope": "project", "note": entry, "destination": ".unitable/wiki/inbox/project_notes.jsonl"}
