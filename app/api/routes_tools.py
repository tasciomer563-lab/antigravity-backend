"""Araclar: PDF kucult / bol / birlestir, resim kucult, video sikistir. POST /api/tools/{arac}"""
import asyncio
import io
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from typing import List
from urllib.parse import quote

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from app.api.routes_any import MIME, ConvertError, _open_image, _save_image

router = APIRouter()
MAX_BYTES = 60 * 1024 * 1024


def _ext(name: str) -> str:
    e = os.path.splitext(name or "")[1].lstrip(".").lower()
    return {"jpeg": "jpg", "tif": "tiff", "heif": "heic"}.get(e, e)


def _parse_pages(spec: str, total: int) -> list[int]:
    pages: list[int] = []
    for part in re.split(r"[,\s]+", spec.strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)(?:-(\d+))?", part)
        if not m:
            raise ConvertError(f"Sayfa aralığı anlaşılmadı: '{part}'. Örnek: 1-3,5")
        a = int(m.group(1))
        b = int(m.group(2) or a)
        for p in range(min(a, b), max(a, b) + 1):
            if 1 <= p <= total and p - 1 not in pages:
                pages.append(p - 1)
    if not pages:
        raise ConvertError(f"Geçerli sayfa yok (PDF {total} sayfa).")
    return pages


def pdf_compress(data: bytes, level: str) -> bytes:
    import pymupdf
    dpi, q = {"az": (200, 85), "orta": (150, 70), "cok": (96, 50)}.get(level, (150, 70))
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        try:
            doc.rewrite_images(dpi_threshold=dpi + 10, dpi_target=dpi, quality=q)
        except Exception as exc:
            print(f"[pdf-kucult] resim yeniden yazma atlandi: {exc}")
        try:
            doc.subset_fonts()
        except Exception:
            pass
        out = doc.tobytes(garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, clean=True)
    finally:
        doc.close()
    return out if len(out) < len(data) else data


def pdf_split(data: bytes, spec: str) -> tuple[bytes, str]:
    import pymupdf
    src = pymupdf.open(stream=data, filetype="pdf")
    try:
        if spec.strip():
            out = pymupdf.open()
            for p in _parse_pages(spec, src.page_count):
                out.insert_pdf(src, from_page=p, to_page=p)
            return out.tobytes(garbage=3, deflate=True), "pdf"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for i in range(src.page_count):
                one = pymupdf.open()
                one.insert_pdf(src, from_page=i, to_page=i)
                zf.writestr(f"sayfa_{i + 1:03d}.pdf", one.tobytes(garbage=3, deflate=True))
                one.close()
        return buf.getvalue(), "zip"
    finally:
        src.close()


def pdf_merge(items: list[tuple[str, bytes]]) -> bytes:
    import pymupdf
    out = pymupdf.open()
    for name, data in items:
        if _ext(name) == "pdf":
            d = pymupdf.open(stream=data, filetype="pdf")
        else:
            d = pymupdf.open(stream=_save_image(_open_image(data), "pdf"), filetype="pdf")
        out.insert_pdf(d)
        d.close()
    return out.tobytes(garbage=3, deflate=True)


def image_shrink(data: bytes, name: str, max_w: int, quality: int, fmt: str) -> tuple[bytes, str]:
    img = _open_image(data)
    if getattr(img, "is_animated", False):
        img.seek(0)
    if max_w and img.width > max_w:
        img = img.resize((max_w, max(1, round(img.height * max_w / img.width))))
    dst = fmt or _ext(name)
    if dst not in ("jpg", "png", "webp", "avif"):
        dst = "jpg"
    if dst == "png":
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return buf.getvalue(), "png"
    return _save_image(img, dst, quality), dst


def video_compress(data: bytes, name: str, level: str) -> bytes:
    crf, h = {"az": (26, 1080), "orta": (30, 720), "cok": (34, 480)}.get(level, (30, 720))
    ff = shutil.which("ffmpeg")
    if not ff:
        raise ConvertError("Sunucuda ffmpeg yok.")
    with tempfile.TemporaryDirectory(prefix="vc_") as tmp:
        inp = os.path.join(tmp, "in." + (_ext(name) or "mp4"))
        out = os.path.join(tmp, "out.mp4")
        Path(inp).write_bytes(data)
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", inp, "-vf", f"scale=-2:'min({h},ih)'",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", out]
        try:
            subprocess.run(cmd, check=True, timeout=900, capture_output=True)
        except subprocess.TimeoutExpired as exc:
            raise ConvertError("Video çok uzun; daha kısa bir video deneyin.") from exc
        except subprocess.CalledProcessError as exc:
            raise ConvertError("Video sıkıştırılamadı.") from exc
        return Path(out).read_bytes()


def _respond(out: bytes, stem: str, ext: str, original: int) -> Response:
    fname = f"{stem}.{ext}"
    return Response(content=out, media_type=MIME.get(ext, "application/octet-stream"), headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}",
        "X-Original-Size": str(original),
        "Access-Control-Expose-Headers": "Content-Disposition, X-Original-Size",
    })


async def _read(files: List[UploadFile]) -> list[tuple[str, bytes]]:
    items, total = [], 0
    for f in files:
        d = await f.read()
        total += len(d)
        if total > MAX_BYTES:
            raise HTTPException(413, "Toplam boyut en fazla 60 MB olabilir.")
        if d:
            items.append((f.filename or "dosya", d))
    if not items:
        raise HTTPException(400, "Dosya seçilmedi.")
    return items


@router.post("/{tool}")
async def run_tool(
    tool: str,
    files: List[UploadFile] = File(...),
    level: str = Form("orta"),
    pages: str = Form(""),
    width: int = Form(0),
    quality: int = Form(75),
    fmt: str = Form(""),
):
    if tool not in ("pdf-kucult", "pdf-bol", "pdf-birlestir", "resim-kucult", "video-sikistir"):
        raise HTTPException(404, "Böyle bir araç yok.")
    items = await _read(files)
    name, data = items[0]
    size = sum(len(d) for _, d in items)
    stem = os.path.splitext(os.path.basename(name))[0] or "dosya"
    try:
        if tool in ("pdf-kucult", "pdf-bol") and _ext(name) != "pdf":
            raise ConvertError("Lütfen bir PDF dosyası seçin.")
        if tool == "pdf-kucult":
            out = await asyncio.to_thread(pdf_compress, data, level)
            return _respond(out, stem + "_kucuk", "pdf", size)
        if tool == "pdf-bol":
            out, ext = await asyncio.to_thread(pdf_split, data, pages)
            return _respond(out, stem + ("_secilen" if ext == "pdf" else "_sayfalar"), ext, size)
        if tool == "pdf-birlestir":
            out = await asyncio.to_thread(pdf_merge, items)
            return _respond(out, "birlestirilmis", "pdf", size)
        if tool == "resim-kucult":
            out, ext = await asyncio.to_thread(image_shrink, data, name, max(0, min(width, 8000)), max(20, min(quality, 95)), fmt)
            return _respond(out, stem + "_kucuk", ext, size)
        out = await asyncio.to_thread(video_compress, data, name, level)
        return _respond(out, stem + "_kucuk", "mp4", size)
    except ConvertError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(422, f"İşlem başarısız: {type(exc).__name__}") from exc
