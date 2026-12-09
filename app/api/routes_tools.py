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
from fastapi.responses import JSONResponse, Response

from app.core import extra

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


def image_resize(data: bytes, name: str, w: int, h: int, mode: str, fmt: str) -> tuple[bytes, str]:
    """sigdir: oran korunur, kutuya sigar | kirp: tam olcu, ortadan kirpar | uzat: tam olcu, oran bozulur."""
    from PIL import Image, ImageOps
    img = _open_image(data)
    if getattr(img, "is_animated", False):
        img.seek(0)
    img = ImageOps.exif_transpose(img)
    w, h = max(0, min(w, 8000)), max(0, min(h, 8000))
    if not w and not h:
        raise ConvertError("Genişlik veya yükseklik girin.")
    if not w:
        w = max(1, round(img.width * h / img.height))
    if not h:
        h = max(1, round(img.height * w / img.width))
    if mode == "kirp":
        img = ImageOps.fit(img, (w, h), method=Image.LANCZOS)
    elif mode == "uzat":
        img = img.resize((w, h), Image.LANCZOS)
    else:
        r = min(w / img.width, h / img.height)
        img = img.resize((max(1, round(img.width * r)), max(1, round(img.height * r))), Image.LANCZOS)
    dst = fmt or _ext(name)
    if dst not in ("jpg", "png", "webp", "avif"):
        dst = "jpg"
    if dst == "png":
        buf = io.BytesIO(); img.save(buf, "PNG", optimize=True)
        return buf.getvalue(), "png"
    return _save_image(img, dst, 92), dst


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
        result = Path(out).read_bytes()
        # Zaten iyi sikistirilmis MP4 buyuyebilir; o zaman orijinali geri ver.
        if _ext(name) == "mp4" and len(result) >= len(data):
            return data
        return result


# ---------------- Ek PDF araclari ----------------
def _font_file() -> str | None:
    for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
              "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf"):
        if os.path.exists(f):
            return f
    return None


def _open_pdf(data: bytes, password: str = ""):
    import pymupdf
    doc = pymupdf.open(stream=data, filetype="pdf")
    if doc.needs_pass:
        if not password or not doc.authenticate(password):
            doc.close()
            raise ConvertError("Bu PDF şifreli. Doğru şifreyi girin.")
    return doc


def pdf_rotate(data: bytes, angle: int, spec: str) -> bytes:
    doc = _open_pdf(data)
    try:
        targets = _parse_pages(spec, doc.page_count) if spec.strip() else range(doc.page_count)
        for i in targets:
            pg = doc[i]
            pg.set_rotation((pg.rotation + angle) % 360)
        return doc.tobytes(garbage=3, deflate=True)
    finally:
        doc.close()


def pdf_delete_pages(data: bytes, spec: str) -> bytes:
    if not spec.strip():
        raise ConvertError("Silinecek sayfaları yazın. Örnek: 2,5-7")
    doc = _open_pdf(data)
    try:
        rm = _parse_pages(spec, doc.page_count)
        if len(rm) >= doc.page_count:
            raise ConvertError("Tüm sayfalar silinemez; en az bir sayfa kalmalı.")
        doc.delete_pages(sorted(rm))
        return doc.tobytes(garbage=3, deflate=True)
    finally:
        doc.close()


def pdf_page_numbers(data: bytes, position: str, start: int) -> bytes:
    import pymupdf
    doc = _open_pdf(data)
    ff = _font_file()
    try:
        total = doc.page_count
        for i, pg in enumerate(doc):
            r = pg.rect
            text = f"{i + start}"
            if position == "alt-sag":
                box = pymupdf.Rect(r.x1 - 120, r.y1 - 40, r.x1 - 30, r.y1 - 18); align = 2
            elif position == "ust-sag":
                box = pymupdf.Rect(r.x1 - 120, 18, r.x1 - 30, 40); align = 2
            else:
                box = pymupdf.Rect(r.x0, r.y1 - 40, r.x1, r.y1 - 18); align = 1
            kw = {"fontfile": ff, "fontname": "numf"} if ff else {"fontname": "helv"}
            pg.insert_textbox(box, text, fontsize=11, align=align, color=(0.2, 0.2, 0.2), **kw)
        try:
            doc.subset_fonts()
        except Exception:
            pass
        return doc.tobytes(garbage=3, deflate=True)
    finally:
        doc.close()


def pdf_watermark(data: bytes, text: str, opacity: float) -> bytes:
    import pymupdf
    text = (text or "").strip()[:60]
    if not text:
        raise ConvertError("Filigran yazısını girin.")
    doc = _open_pdf(data)
    ff = _font_file()
    try:
        for pg in doc:
            r = pg.rect
            size = max(24, min(90, int(min(r.width, r.height) / max(4, len(text)) * 1.6)))
            center = pymupdf.Point(r.width / 2, r.height / 2)
            tl = pymupdf.TextWriter(r, opacity=opacity, color=(0.55, 0.55, 0.55))
            font = pymupdf.Font(fontfile=ff) if ff else pymupdf.Font("helv")
            w = font.text_length(text, fontsize=size)
            tl.append(pymupdf.Point(center.x - w / 2, center.y + size / 3), text, font=font, fontsize=size)
            tl.write_text(pg, morph=(center, pymupdf.Matrix(35)))
        try:
            doc.subset_fonts()
        except Exception:
            pass
        return doc.tobytes(garbage=3, deflate=True)
    finally:
        doc.close()


def pdf_protect(data: bytes, password: str) -> bytes:
    import pymupdf
    if len(password) < 4:
        raise ConvertError("Şifre en az 4 karakter olmalı.")
    doc = _open_pdf(data)
    try:
        perm = pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_COPY | pymupdf.PDF_PERM_ACCESSIBILITY
        return doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw=password + "_o", permissions=perm, garbage=3, deflate=True)
    finally:
        doc.close()


def pdf_unlock(data: bytes, password: str) -> bytes:
    import pymupdf
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        if not doc.is_encrypted and not doc.needs_pass:
            raise ConvertError("Bu PDF zaten şifresiz.")
        if doc.needs_pass and not doc.authenticate(password):
            raise ConvertError("Şifre yanlış. Bu araç yalnızca şifresini bildiğiniz PDF'ler içindir.")
        return doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_NONE, garbage=3, deflate=True)
    finally:
        doc.close()


def pdf_extract_images(data: bytes) -> tuple[bytes, str]:
    doc = _open_pdf(data)
    buf = io.BytesIO(); n = 0; seen = set()
    try:
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for pno, pg in enumerate(doc, 1):
                for img in pg.get_images(full=True):
                    xref = img[0]
                    if xref in seen:
                        continue
                    seen.add(xref)
                    info = doc.extract_image(xref)
                    if not info or info.get("width", 0) < 32:
                        continue
                    n += 1
                    zf.writestr(f"sayfa{pno:03d}_resim{n:03d}.{info.get('ext', 'png')}", info["image"])
    finally:
        doc.close()
    if not n:
        raise ConvertError("Bu PDF'te çıkarılabilecek resim bulunamadı.")
    return buf.getvalue(), "zip"


# ---------------- Ses / video kesme ----------------
def _ts(v: str) -> str:
    v = (v or "").strip()
    if not v:
        return ""
    if not re.fullmatch(r"\d{1,2}(:\d{1,2}){0,2}(\.\d+)?", v):
        raise ConvertError(f"Zaman biçimi anlaşılmadı: '{v}'. Örnek: 1:30 veya 0:01:30")
    return v


def media_cut(data: bytes, name: str, start: str, end: str, mute: bool = False) -> tuple[bytes, str]:
    ext = _ext(name) or "mp4"
    audio_only = ext in ("mp3", "wav", "m4a", "aac", "ogg", "flac", "opus", "wma")
    ff = shutil.which("ffmpeg")
    if not ff:
        raise ConvertError("Sunucuda ffmpeg yok.")
    out_ext = ext if ext in ("mp3", "wav", "m4a", "ogg", "flac", "mp4", "webm", "mov", "mkv") else ("mp3" if audio_only else "mp4")
    with tempfile.TemporaryDirectory(prefix="cut_") as tmp:
        inp = os.path.join(tmp, f"in.{ext}"); out = os.path.join(tmp, f"out.{out_ext}")
        Path(inp).write_bytes(data)
        cmd = [ff, "-y", "-hide_banner", "-loglevel", "error"]
        s, e = _ts(start), _ts(end)
        if s:
            cmd += ["-ss", s]
        cmd += ["-i", inp]
        if e:
            # -ss girisin onundeyken -to, kesilmis zamana gore calisir; sureye cevir
            def sec(t):
                parts = [float(x) for x in t.split(":")]
                v = 0.0
                for p in parts:
                    v = v * 60 + p
                return v
            dur = sec(e) - (sec(s) if s else 0)
            if dur <= 0:
                raise ConvertError("Bitiş zamanı başlangıçtan sonra olmalı.")
            cmd += ["-t", f"{dur:.3f}"]
        if mute:
            cmd += ["-an", "-c:v", "copy"]
        elif audio_only:
            pass
        else:
            cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p", "-c:a", "aac"] if out_ext in ("mp4", "mov", "mkv") else []
        cmd.append(out)
        try:
            subprocess.run(cmd, check=True, timeout=900, capture_output=True)
        except subprocess.CalledProcessError as exc:
            raise ConvertError("Dosya işlenemedi.") from exc
        except subprocess.TimeoutExpired as exc:
            raise ConvertError("İşlem çok uzun sürdü.") from exc
        return Path(out).read_bytes(), out_ext


def qr_code(text: str, fmt: str) -> tuple[bytes, str]:
    import segno
    text = (text or "").strip()
    if not text:
        raise ConvertError("QR koda dönüştürülecek metni veya bağlantıyı yazın.")
    if len(text) > 1500:
        raise ConvertError("Metin çok uzun (en fazla 1500 karakter).")
    qr = segno.make(text, error="m")
    buf = io.BytesIO()
    if fmt == "svg":
        qr.save(buf, kind="svg", scale=10, border=2)
        return buf.getvalue(), "svg"
    qr.save(buf, kind="png", scale=12, border=2)
    return buf.getvalue(), "png"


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


PDF_TOOLS = {"pdf-kucult", "pdf-bol", "pdf-dondur", "pdf-sayfa-sil", "pdf-sayfa-numarasi", "pdf-filigran",
             "pdf-sifrele", "pdf-sifre-kaldir", "pdf-resim-ayikla"}
PDF_TOOLS |= {"pdf-sayfa-sirala", "pdf-sayfa-cikar", "pdf-onizleme"}
ALL_TOOLS = PDF_TOOLS | {"resimden-pdf", "exif-sil", "video-gif", "ses-yukselt", "video-dondur", "belge-karsilastir", "pdf-birlestir", "resim-kucult", "resim-boyutlandir", "video-sikistir", "video-kes", "ses-kes", "videodan-sesi-kaldir", "qr-kod"}


@router.post("/{tool}")
async def run_tool(
    tool: str,
    files: List[UploadFile] = File(None),
    level: str = Form("orta"),
    pages: str = Form(""),
    width: int = Form(0),
    height: int = Form(0),
    mode: str = Form("sigdir"),
    quality: int = Form(75),
    fmt: str = Form(""),
    angle: int = Form(90),
    position: str = Form("alt-orta"),
    start: str = Form(""),
    end: str = Form(""),
    text: str = Form(""),
    opacity: float = Form(0.25),
    password: str = Form(""),
    sayfa: str = Form("a4"),
    orient: str = Form("otomatik"),
    margin: str = Form("kucuk"),
    fps: int = Form(10),
):
    if tool not in ALL_TOOLS:
        raise HTTPException(404, "Böyle bir araç yok.")
    try:
        if tool == "qr-kod":
            out, ext = await asyncio.to_thread(qr_code, text, fmt)
            return _respond(out, "qr_kod", ext, 0)
        items = await _read(files or [])
        name, data = items[0]
        size = sum(len(d) for _, d in items)
        stem = os.path.splitext(os.path.basename(name))[0] or "dosya"
        if tool in PDF_TOOLS and _ext(name) != "pdf":
            raise ConvertError("Lütfen bir PDF dosyası seçin.")
        if tool == "pdf-onizleme":
            return JSONResponse(await asyncio.to_thread(extra.pdf_thumbs, data))
        if tool == "belge-karsilastir":
            if len(items) < 2:
                raise ConvertError("Karşılaştırmak için iki dosya seçin.")
            from app.api.routes_any import _lo
            return JSONResponse(await asyncio.to_thread(extra.compare_docs, items[0], items[1], _lo))
        if tool == "pdf-sayfa-sirala":
            return _respond(await asyncio.to_thread(extra.pdf_reorder, data, pages), stem + "_sirali", "pdf", size)
        if tool == "pdf-sayfa-cikar":
            if not pages.strip():
                raise ConvertError("Almak istediğiniz sayfaları seçin veya yazın (örn. 2,5-7).")
            out, ext = await asyncio.to_thread(pdf_split, data, pages)
            return _respond(out, stem + "_secilen", ext, size)
        if tool == "resimden-pdf":
            return _respond(await asyncio.to_thread(extra.images_to_pdf, items, _open_image, sayfa, orient, margin), stem if len(items) == 1 else "resimler", "pdf", size)
        if tool == "exif-sil":
            out, ext = await asyncio.to_thread(extra.strip_exif, data, _ext(name), _open_image)
            return _respond(out, stem + "_temiz", ext, size)
        if tool == "video-gif":
            return _respond(await asyncio.to_thread(extra.video_to_gif, data, _ext(name), start, end, width, fps), stem, "gif", size)
        if tool == "ses-yukselt":
            out, ext = await asyncio.to_thread(extra.audio_louder, data, _ext(name))
            return _respond(out, stem + "_yuksek", ext, size)
        if tool == "video-dondur":
            return _respond(await asyncio.to_thread(extra.video_rotate, data, _ext(name), angle), stem + "_dondurulmus", "mp4", size)
        if tool == "pdf-kucult":
            return _respond(await asyncio.to_thread(pdf_compress, data, level), stem + "_kucuk", "pdf", size)
        if tool == "pdf-bol":
            out, ext = await asyncio.to_thread(pdf_split, data, pages)
            return _respond(out, stem + ("_secilen" if ext == "pdf" else "_sayfalar"), ext, size)
        if tool == "pdf-birlestir":
            return _respond(await asyncio.to_thread(pdf_merge, items), "birlestirilmis", "pdf", size)
        if tool == "pdf-dondur":
            a = angle if angle in (90, 180, 270) else 90
            return _respond(await asyncio.to_thread(pdf_rotate, data, a, pages), stem + "_dondurulmus", "pdf", size)
        if tool == "pdf-sayfa-sil":
            return _respond(await asyncio.to_thread(pdf_delete_pages, data, pages), stem + "_duzenlenmis", "pdf", size)
        if tool == "pdf-sayfa-numarasi":
            try:
                st = int(start or 1)
            except ValueError:
                st = 1
            return _respond(await asyncio.to_thread(pdf_page_numbers, data, position, max(0, st)), stem + "_numarali", "pdf", size)
        if tool == "pdf-filigran":
            return _respond(await asyncio.to_thread(pdf_watermark, data, text, max(0.05, min(opacity, 0.9))), stem + "_filigranli", "pdf", size)
        if tool == "pdf-sifrele":
            return _respond(await asyncio.to_thread(pdf_protect, data, password), stem + "_sifreli", "pdf", size)
        if tool == "pdf-sifre-kaldir":
            return _respond(await asyncio.to_thread(pdf_unlock, data, password), stem + "_sifresiz", "pdf", size)
        if tool == "pdf-resim-ayikla":
            out, ext = await asyncio.to_thread(pdf_extract_images, data)
            return _respond(out, stem + "_resimler", ext, size)
        if tool == "resim-kucult":
            out, ext = await asyncio.to_thread(image_shrink, data, name, max(0, min(width, 8000)), max(20, min(quality, 95)), fmt)
            return _respond(out, stem + "_kucuk", ext, size)
        if tool == "resim-boyutlandir":
            out, ext = await asyncio.to_thread(image_resize, data, name, width, height, mode, fmt)
            return _respond(out, stem + f"_{width or 'x'}x{height or 'x'}", ext, size)
        if tool == "video-sikistir":
            return _respond(await asyncio.to_thread(video_compress, data, name, level), stem + "_kucuk", "mp4", size)
        if tool in ("video-kes", "ses-kes"):
            out, ext = await asyncio.to_thread(media_cut, data, name, start, end)
            return _respond(out, stem + "_kesit", ext, size)
        out, ext = await asyncio.to_thread(media_cut, data, name, "", "", True)
        return _respond(out, stem + "_sessiz", ext, size)
    except ConvertError as exc:
        raise HTTPException(422, str(exc)) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(422, f"İşlem başarısız: {type(exc).__name__}") from exc
