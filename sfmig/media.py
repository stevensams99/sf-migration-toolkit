"""Binary <-> text conversion for images, video, audio and any other binary file.

Why chunks: an Excel cell holds at most 32,767 characters. A 100 KB photo is ~137,000
Base64 characters, so it cannot fit in one cell. We split the Base64 text into chunks of
CHUNK_SIZE characters, one row per chunk, keyed by media_id + chunk_no, and keep a SHA-256
hash so the file can be rebuilt and verified byte-for-byte (see restore_media).
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import mimetypes
import os
import re
import shutil
import subprocess
from typing import Dict, List, Optional

import pandas as pd

EXCEL_CELL_LIMIT = 32_767
CHUNK_SIZE = 32_000
EXCEL_MAX_ROWS = 1_048_576


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def encode_file(path: str, options: Optional[dict] = None) -> Dict:
    """Return a metadata dict for one binary file, including its Base64 text (if within size limit)."""
    options = options or {}
    max_mb = float(options.get("max_media_mb", 25))
    size = os.path.getsize(path)
    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
    rec: Dict = {
        "media_id": "",
        "file_name": os.path.basename(path),
        "relative_path": path,
        "mime_type": mime,
        "category": mime.split("/")[0] if "/" in mime else "binary",
        "size_bytes": size,
        "sha256": "",
        "width": "", "height": "", "duration_sec": "", "codec": "",
        "key": "",
        "extracted_text": "",
        "encoding": "base64",
        "base64_length": 0,
        "chunks": 0,
        "status": "OK",
        "note": "",
        "base64": "",
    }
    with open(path, "rb") as f:
        data = f.read()
    rec["sha256"] = sha256_bytes(data)
    rec["media_id"] = rec["sha256"][:16]

    key_regex = options.get("media_key_regex")
    if key_regex:
        m = re.search(key_regex, rec["file_name"])
        if m:
            rec["key"] = m.group(1) if m.groups() else m.group(0)

    if rec["category"] == "image":
        data, rec = _image_meta(data, rec, options)
    elif rec["category"] in ("video", "audio"):
        rec.update(_ffprobe(path))

    if size > max_mb * 1024 * 1024:
        rec["status"] = "TOO_LARGE"
        rec["note"] = (f"File is {size / 1048576:.1f} MB (> max_media_mb={max_mb}). Not embedded; "
                       f"keep the file and reference it by path/sha256, or raise the limit.")
        return rec

    b64 = base64.b64encode(data).decode("ascii")
    rec["base64"] = b64
    rec["base64_length"] = len(b64)
    rec["chunks"] = max(1, -(-len(b64) // CHUNK_SIZE))
    return rec


def _image_meta(data: bytes, rec: Dict, options: dict):
    try:
        from PIL import Image, ImageOps
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)
        rec["width"], rec["height"] = img.size
        max_px = options.get("image_max_px")
        if max_px and max(img.size) > int(max_px):
            # Optional downscale (e.g. employee photos) - re-encode, keep note
            img.thumbnail((int(max_px), int(max_px)))
            fmt = options.get("image_format", "JPEG")
            buf = io.BytesIO()
            (img.convert("RGB") if fmt.upper() == "JPEG" else img).save(buf, format=fmt, quality=88)
            data = buf.getvalue()
            rec["note"] = f"Downscaled to max {max_px}px as {fmt}; sha256 is of the ORIGINAL file"
            rec["width"], rec["height"] = img.size
            rec["mime_type"] = f"image/{fmt.lower()}"
        if options.get("ocr", False):
            try:
                import pytesseract
                rec["extracted_text"] = pytesseract.image_to_string(img).strip()[:CHUNK_SIZE]
            except Exception as e:  # tesseract missing etc.
                rec["note"] = (rec["note"] + f"; OCR failed: {e}").strip("; ")
    except Exception as e:
        rec["note"] = f"Image could not be opened: {e}"
        rec["status"] = "WARNING"
    return data, rec


def _ffprobe(path: str) -> Dict:
    if not shutil.which("ffprobe"):
        return {"note": "ffprobe not installed - no duration/codec info"}
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format",
                              "-show_streams", path], capture_output=True, text=True, timeout=60)
        info = json.loads(out.stdout or "{}")
        res: Dict = {}
        if "format" in info:
            res["duration_sec"] = round(float(info["format"].get("duration", 0) or 0), 2)
        for s in info.get("streams", []):
            if s.get("codec_type") == "video":
                res["width"], res["height"] = s.get("width", ""), s.get("height", "")
                res["codec"] = s.get("codec_name", "")
                break
            if s.get("codec_type") == "audio" and not res.get("codec"):
                res["codec"] = s.get("codec_name", "")
        return res
    except Exception as e:
        return {"note": f"ffprobe failed: {e}"}


def split_chunks(records: List[Dict]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """records (with 'base64') -> (index_df without base64, chunks_df [media_id, chunk_no, total, data])."""
    idx, chunks = [], []
    for r in records:
        b64 = r.get("base64", "") or ""
        r2 = {k: v for k, v in r.items() if k != "base64"}
        idx.append(r2)
        total = r2.get("chunks", 0)
        for i in range(0, len(b64), CHUNK_SIZE):
            chunks.append({"media_id": r["media_id"], "chunk_no": i // CHUNK_SIZE + 1,
                           "total_chunks": total, "data": b64[i:i + CHUNK_SIZE]})
    return pd.DataFrame(idx), pd.DataFrame(chunks, columns=["media_id", "chunk_no", "total_chunks", "data"])


def write_media_workbook(records: List[Dict], out_path: str) -> str:
    """Write Media index + MediaChunks sheets. Falls back to CSV for chunks if > Excel row limit."""
    idx, chunks = split_chunks(records)
    with pd.ExcelWriter(out_path, engine="openpyxl") as xw:
        idx.to_excel(xw, sheet_name="Media", index=False)
        if len(chunks) < EXCEL_MAX_ROWS - 1:
            chunks.to_excel(xw, sheet_name="MediaChunks", index=False)
        else:
            csv_path = os.path.splitext(out_path)[0] + "_chunks.csv"
            chunks.to_csv(csv_path, index=False)
            pd.DataFrame({"info": [f"Too many chunks for Excel; see {csv_path}"]}).to_excel(
                xw, sheet_name="MediaChunks", index=False)
        pd.DataFrame({"how_to_restore": [
            "Rows in MediaChunks with the same media_id, sorted by chunk_no, joined together = Base64 text.",
            "Base64-decode that text to get the original file bytes; check SHA-256 against Media.sha256.",
            "Or run:  python -m sfmig restore-media <this workbook> <output folder>",
        ]}).to_excel(xw, sheet_name="README", index=False)
    return out_path


def restore_media(workbook: str, out_dir: str) -> List[Dict]:
    """Rebuild original files from a media workbook and verify hashes."""
    os.makedirs(out_dir, exist_ok=True)
    idx = pd.read_excel(workbook, sheet_name="Media", dtype=str).fillna("")
    chunks = pd.read_excel(workbook, sheet_name="MediaChunks", dtype=str).fillna("")
    if "data" not in chunks.columns:
        csv_path = os.path.splitext(workbook)[0] + "_chunks.csv"
        chunks = pd.read_csv(csv_path, dtype=str).fillna("")
    chunks["chunk_no"] = chunks["chunk_no"].astype(int)
    results = []
    for _, r in idx.iterrows():
        parts = chunks[chunks["media_id"] == r["media_id"]].sort_values("chunk_no")
        if parts.empty:
            results.append({"file_name": r["file_name"], "status": "NO_DATA"})
            continue
        data = base64.b64decode("".join(parts["data"]))
        target = os.path.join(out_dir, os.path.basename(r["file_name"]))
        with open(target, "wb") as f:
            f.write(data)
        ok = sha256_bytes(data) == r["sha256"] or "Downscaled" in r.get("note", "")
        results.append({"file_name": r["file_name"], "status": "OK" if ok else "HASH_MISMATCH", "path": target})
    return results
