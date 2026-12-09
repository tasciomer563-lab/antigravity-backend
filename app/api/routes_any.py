"""Evrensel donusturucu: her bicimden desteklenen her bicime. POST /api/convert"""
import asyncio
import io
import os
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import quote

from typing import List

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from app.core import stats
from app.core.formats import CATEGORY_NAMES, FORMATS, INPUT_ALIASES, targets_for

router = APIRouter()
MAX_BYTES = 60 * 1024 * 1024

MIME = {
    "pdf": "application/pdf", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "doc": "application/msword", "odt": "application/vnd.oasis.opendocument.text", "rtf": "application/rtf",
    "txt": "text/plain; charset=utf-8", "html": "text/html; charset=utf-8", "md": "text/markdown; charset=utf-8",
    "epub": "application/epub+zip", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "xls": "application/vnd.ms-excel", "ods": "application/vnd.oasis.opendocument.spreadsheet", "csv": "text/csv; charset=utf-8",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation", "ppt": "application/vnd.ms-powerpoint",
    "odp": "application/vnd.oasis.opendocument.presentation", "jpg": "image/jpeg", "png": "image/png", "webp": "image/webp",
    "gif": "image/gif", "bmp": "image/bmp", "tiff": "image/tiff", "ico": "image/x-icon", "avif": "image/avif",
    "mp3": "audio/mpeg", "wav": "audio/wav", "m4a": "audio/mp4", "aac": "audio/aac", "ogg": "audio/ogg", "flac": "audio/flac",
    "opus": "audio/opus", "mp4": "video/mp4", "webm": "video/webm", "mkv": "video/x-matroska", "avi": "video/x-msvideo",
    "mov": "video/quicktime", "zip": "application/zip",
}

LO_FILTERS = {
    "docx": 'docx:MS Word 2007 XML', "doc": "doc:MS Word 97", "odt": "odt", "rtf": "rtf:Rich Text Format",
    "txt": "txt:Text (encoded):UTF8", "html": "html:XHTML Writer File:UTF8", "epub": "epub", "pdf": "pdf",
    "xlsx": "xlsx:Calc MS Excel 2007 XML", "xls": "xls:MS Excel 97", "ods": "ods",
    "csv": "csv:Text - txt - csv (StarCalc):44,34,76", "pptx": "pptx:Impress MS PowerPoint 2007 XML",
    "ppt": "ppt:MS PowerPoint 97", "odp": "odp",
}


class ConvertError(Exception):
    pass


# ---------- LibreOffice ----------
def _lo(data: bytes, src: str, dst: str) -> bytes:
    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        raise ConvertError("Bu dönüşüm için sunucuda LibreOffice gerekli.")
    with tempfile.TemporaryDirectory(prefix="any_") as tmp:
        inp = os.path.join(tmp, f"girdi.{src}")
        Path(inp).write_bytes(data)
        outdir = os.path.join(tmp, "out")
        os.makedirs(outdir)
        cmd = [soffice, f"-env:UserInstallation={Path(tmp, 'p').as_uri()}", "--headless"]
        if src in ("html", "txt", "md"):
            cmd.append("--infilter=" + ("HTML (StarWriter)" if src == "html" else "Text (encoded):UTF8"))
        cmd += ["--convert-to", LO_FILTERS.get(dst, dst), "--outdir", outdir, inp]
        try:
            subprocess.run(cmd, check=True, timeout=180, capture_output=True)
        except subprocess.TimeoutExpired as exc:
            raise ConvertError("Dönüşüm zaman aşımına uğradı.") from exc
        except subprocess.CalledProcessError as exc:
            raise ConvertError("LibreOffice dosyayı çeviremedi.") from exc
        files = os.listdir(outdir)
        if not files:
            raise ConvertError("Çıktı üretilemedi (dosya bozuk veya desteklenmiyor olabilir).")
        return Path(outdir, files[0]).read_bytes()


# ---------- Resim ----------
def _open_image(data: bytes):
    from PIL import Image
    try:
        import pillow_heif  # noqa
        pillow_heif.register_heif_opener()
    except Exception:
        pass
    try:
        import pillow_avif  # noqa
    except Exception:
        pass
    img = Image.open(io.BytesIO(data))
    img.load()
    return img


def _save_image(img, dst: str, quality: int = 90) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    if dst in ("jpg", "bmp", "pdf") or (dst == "avif"):
        if img.mode in ("RGBA", "LA", "P"):
            bg = Image.new("RGB", img.size, "white")
            rgba = img.convert("RGBA")
            bg.paste(rgba, mask=rgba.split()[-1])
            img = bg
        elif img.mode != "RGB":
            img = img.convert("RGB")
    fmt = {"jpg": "JPEG", "tiff": "TIFF", "ico": "ICO", "avif": "AVIF"}.get(dst, dst.upper())
    kw = {}
    if dst in ("jpg", "webp", "avif"):
        kw["quality"] = quality
    if dst == "ico":
        img = img.copy()
        img.thumbnail((256, 256))
        kw["sizes"] = [(s, s) for s in (16, 32, 48, 64, 128, 256) if s <= max(img.size)] or [(16, 16)]
    if dst == "pdf":
        kw["resolution"] = 150
    img.save(buf, fmt, **kw)
    return buf.getvalue()


def _image_convert(data: bytes, src: str, dst: str) -> bytes:
    try:
        img = _open_image(data)
    except Exception:
        if src in ("avif", "heic"):
            return _ffmpeg(data, src, "png" if dst == "png" else dst) if dst not in ("pdf", "ico", "tiff") else _save_image(_open_image(_ffmpeg(data, src, "png")), dst)
        raise ConvertError("Resim açılamadı.")
    if dst == "gif" and getattr(img, "is_animated", False):
        buf = io.BytesIO()
        img.save(buf, "GIF", save_all=True)
        return buf.getvalue()
    if getattr(img, "is_animated", False):
        img.seek(0)
    try:
        return _save_image(img, dst)
    except (KeyError, OSError):
        if dst == "avif":
            return _ffmpeg(_save_image(img, "png"), "png", "avif")
        raise


# ---------- PDF ----------
def _pdf_to_images(data: bytes, dst: str) -> tuple[bytes, str]:
    import pymupdf
    doc = pymupdf.open(stream=data, filetype="pdf")
    pages = []
    try:
        for page in doc:
            pix = page.get_pixmap(dpi=150, alpha=False)
            png = pix.tobytes("png")
            pages.append(png if dst == "png" else _save_image(_open_image(png), dst))
    finally:
        doc.close()
    if not pages:
        raise ConvertError("PDF'te sayfa yok.")
    if len(pages) == 1:
        return pages[0], dst
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, p in enumerate(pages, 1):
            zf.writestr(f"sayfa_{i:03d}.{dst}", p)
    return buf.getvalue(), "zip"


def _pdf_convert(data: bytes, dst: str, name: str) -> tuple[bytes, str]:
    if dst in ("jpg", "png", "webp"):
        return _pdf_to_images(data, dst)
    if dst in ("docx", "odt", "rtf", "txt", "md", "html"):
        from app.core import extra
        chars, n = extra.pdf_text_chars(data)
        if n and chars < 40 * n:  # taranmis PDF: yazi yok -> OCR
            page_html = extra.ocr_pdf_html(data)
            if dst == "html":
                return page_html, dst
            return _lo(page_html, "html", "txt" if dst == "md" else dst), dst
    if dst == "txt":
        import pymupdf
        doc = pymupdf.open(stream=data, filetype="pdf")
        text = "\n\n".join(p.get_text() for p in doc)
        doc.close()
        if text.strip():
            return text.encode("utf-8"), dst
    from app.api import routes_document as rd
    base = dst if dst in ("docx", "xlsx", "pptx", "txt", "md") else "docx"
    parsed = rd._parse_input_files([(name, data)], 1240, "")
    out = rd._build_target_bytes(parsed, base, 85, None)
    if base == dst:
        return out, dst
    return _lo(out, "docx", dst), dst


# ---------- Ses / Video ----------
def _ffmpeg(data: bytes, src: str, dst: str) -> bytes:
    ff = shutil.which("ffmpeg")
    if not ff:
        raise ConvertError("Sunucuda ffmpeg yok.")
    with tempfile.TemporaryDirectory(prefix="ff_") as tmp:
        inp = os.path.join(tmp, f"in.{src}")
        out = os.path.join(tmp, f"out.{dst}")
        Path(inp).write_bytes(data)
        args = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", inp]
        if dst == "gif":
            args += ["-t", "15", "-vf", "fps=10,scale=480:-1:flags=lanczos,split[a][b];[a]palettegen[p];[b][p]paletteuse"]
        elif dst in ("mp3", "wav", "m4a", "aac", "ogg", "flac", "opus") and FORMATS[src][1] == "video":
            args += ["-vn"]
        if dst == "mp3":
            args += ["-c:a", "libmp3lame", "-q:a", "2"]
        elif dst in ("m4a", "aac"):
            args += ["-c:a", "aac", "-b:a", "192k"]
        elif dst == "ogg":
            args += ["-c:a", "libvorbis", "-q:a", "5"]
        elif dst == "opus":
            args += ["-c:a", "libopus", "-b:a", "96k"]
        elif dst == "mp4" or dst == "mov":
            args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart"]
        elif dst == "webm":
            args += ["-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-b:v", "0", "-crf", "35", "-c:a", "libopus"]
        elif dst == "avi":
            args += ["-c:v", "mpeg4", "-q:v", "5", "-c:a", "libmp3lame"]
        elif dst == "mkv":
            args += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac"]
        args.append(out)
        try:
            subprocess.run(args, check=True, timeout=600, capture_output=True)
        except subprocess.TimeoutExpired as exc:
            raise ConvertError("Dönüşüm çok uzun sürdü; daha kısa bir dosya deneyin.") from exc
        except subprocess.CalledProcessError as exc:
            msg = exc.stderr.decode("utf-8", "ignore")[-200:]
            raise ConvertError(f"ffmpeg hatası: {msg}") from exc
        return Path(out).read_bytes()


# ---------- Yonlendirici ----------
def convert_bytes(data: bytes, name: str, dst: str) -> tuple[bytes, str]:
    src = os.path.splitext(name)[1].lstrip(".").lower()
    src = INPUT_ALIASES.get(src, src)
    if src not in FORMATS:
        raise ConvertError(f".{src or '?'} biçimi desteklenmiyor.")
    allowed = targets_for(src)
    if dst not in allowed:
        raise ConvertError(f"{FORMATS[src][0]} → {dst.upper()} dönüşümü yok. Seçenekler: {', '.join(allowed)}")
    cat = FORMATS[src][1]
    if cat == "resim":
        return _image_convert(data, src, dst), dst
    if cat in ("ses", "video"):
        return _ffmpeg(data, src, dst), dst
    if src == "pdf":
        try:
            import fitz
            with fitz.open(stream=data, filetype="pdf") as doc:
                locked = doc.needs_pass
        except Exception:
            locked = False
        if locked:
            raise ConvertError("Bu PDF şifreli. Şifresini biliyorsanız önce PDF Şifre Kaldır aracıyla açın, sonra tekrar çevirin.")
        return _pdf_convert(data, dst, name)
    # belge / tablo / sunum
    from app.core import extra
    if src == "udf":
        data, src = extra.udf_to_html(data), "html"
        if dst == "html":
            return data, dst
    if src == "xlsx" and dst == "pdf":
        data = extra.xlsx_fit_width(data)
    if src == "md":
        try:
            import markdown
            data = ("<html><meta charset='utf-8'><body>" + markdown.markdown(data.decode("utf-8", "ignore")) + "</body></html>").encode()
            src = "html"
        except ImportError:
            src = "txt"
        if dst == "html":
            return data, dst
    if dst in ("jpg", "png"):
        return _pdf_to_images(_lo(data, src, "pdf"), dst)
    if dst == "txt" and src == "html":
        import re as _re, html as _h
        t = _re.sub(r"</p>|<br>", chr(10), data.decode("utf-8", "ignore"))
        return _h.unescape(_re.sub(r"<[^>]+>", "", t)).strip().encode("utf-8"), dst
    if dst == "md":
        txt = _lo(data, src, "txt")
        return txt, dst
    return _lo(data, src, dst), dst


@router.get("/formats")
def formats():
    return {
        "categories": CATEGORY_NAMES,
        "formats": {k: {"name": v[0], "category": v[1], "targets": targets_for(k)} for k, v in FORMATS.items()},
    }


@router.post("")
async def convert(file: UploadFile = File(...), to: str = Form(...)):
    data = await file.read()
    if not data:
        raise HTTPException(400, "Dosya boş.")
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "Dosya en fazla 60 MB olabilir.")
    dst = INPUT_ALIASES.get(to.lower().strip(". "), to.lower().strip(". "))
    name = file.filename or "dosya"
    key = f"{os.path.splitext(name)[1].lstrip('.').lower()}->{dst}"
    try:
        out, ext = await asyncio.to_thread(convert_bytes, data, name, dst)
    except ConvertError as exc:
        stats.record(key, False, str(exc))
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        stats.record(key, False, type(exc).__name__)
        raise HTTPException(422, f"Dönüştürme başarısız: {type(exc).__name__}") from exc
    stats.record(key, True)
    stem = os.path.splitext(os.path.basename(name))[0] or "donusturuldu"
    fname = f"{stem}.{ext}"
    return Response(
        content=out,
        media_type=MIME.get(ext, "application/octet-stream"),
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}",
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )


@router.post("/batch")
async def convert_batch(files: List[UploadFile] = File(...), to: str = Form(...)):
    """Birden cok dosyayi ayni bicime cevirip tek ZIP olarak dondurur."""
    if len(files) > 30:
        raise HTTPException(400, "Tek seferde en fazla 30 dosya çevrilebilir.")
    items, total = [], 0
    for f in files:
        d = await f.read()
        total += len(d)
        if total > MAX_BYTES:
            raise HTTPException(413, "Dosyaların toplamı en fazla 60 MB olabilir.")
        if d:
            items.append((f.filename or "dosya", d))
    if not items:
        raise HTTPException(400, "Dosya seçilmedi.")
    dst = INPUT_ALIASES.get(to.lower().strip(". "), to.lower().strip(". "))

    def work():
        buf, errors, used, ok = io.BytesIO(), [], set(), 0
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in items:
                try:
                    out, ext = convert_bytes(data, name, dst)
                except ConvertError as exc:
                    errors.append(f"{name}: {exc}"); continue
                except Exception as exc:
                    errors.append(f"{name}: dönüştürülemedi ({type(exc).__name__})"); continue
                stem = os.path.splitext(os.path.basename(name))[0] or "dosya"
                fname, i = f"{stem}.{ext}", 2
                while fname in used:
                    fname, i = f"{stem}_{i}.{ext}", i + 1
                used.add(fname); z.writestr(fname, out); ok += 1
            if errors:
                z.writestr("HATALAR.txt", chr(10).join(errors))
        return buf.getvalue(), ok, errors

    out, ok, errors = await asyncio.to_thread(work)
    stats.record(f"toplu->{dst}", ok > 0, errors[0] if errors else "")
    if not ok:
        raise HTTPException(422, "Hiçbir dosya çevrilemedi. " + (errors[0] if errors else ""))
    return Response(content=out, media_type="application/zip", headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote('donusturulenler_' + dst + '.zip')}",
        "X-Converted": str(ok), "X-Failed": str(len(errors)),
        "Access-Control-Expose-Headers": "Content-Disposition, X-Converted, X-Failed"})
