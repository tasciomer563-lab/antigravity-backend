"""Ek donusum ve araclar: UDF, OCR'li PDF, Excel sigdirma, resimden PDF, EXIF silme,
ayarli GIF, ses yukseltme, video dondurme, PDF onizleme/siralama, PDF karsilastirma."""
import base64
import difflib
import html
import io
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path


from app.api.routes_any import ConvertError


class ExtraError(ConvertError):
    pass


# ---------------- UDF (UYAP Doküman Editörü) ----------------
_ALIGN = {"0": "left", "1": "center", "2": "right", "3": "justify"}


def _udf_runs(par, text):
    out = []
    for c in par:
        tag = c.tag.lower()
        if tag not in ("content", "field", "space", "tab"):
            continue
        try:
            s, n = int(c.get("startOffset", "0")), int(c.get("length", "0"))
        except ValueError:
            continue
        t = text[s:s + n]
        if tag == "tab":
            t = t or "\t"
        if not t:
            continue
        t = html.escape(t).replace("\t", "&emsp;").replace("\n", "<br>")
        st = []
        if c.get("bold") == "true":
            t = f"<b>{t}</b>"
        if c.get("italic") == "true":
            t = f"<i>{t}</i>"
        if c.get("underline") == "true":
            t = f"<u>{t}</u>"
        if c.get("size"):
            st.append(f"font-size:{c.get('size')}pt")
        if c.get("family"):
            st.append(f"font-family:'{html.escape(c.get('family'))}'")
        out.append(f'<span style="{";".join(st)}">{t}</span>' if st else t)
    return "".join(out)


def _udf_par(par, text):
    al = _ALIGN.get(par.get("Alignment", "0"), "left")
    ind = par.get("LeftIndent") or par.get("leftIndent")
    st = f"text-align:{al};margin:0 0 4pt 0"
    if ind:
        try:
            st += f";margin-left:{float(ind):.0f}pt"
        except ValueError:
            pass
    body = _udf_runs(par, text)
    while body.endswith("<br>") or body.endswith("<br></b>") or body.endswith("<br></span>"):
        body = re.sub(r"<br>((?:</[a-z]+>)*)$", r"", body)
    body = body or "&nbsp;"
    return f'<p style="{st}">{body}</p>'


def _udf_elements(node, text):
    parts = []
    for el in node:
        tag = el.tag.lower()
        if tag == "paragraph":
            parts.append(_udf_par(el, text))
        elif tag == "table":
            rows = []
            for row in el:
                if row.tag.lower() != "row":
                    continue
                cells = [f'<td style="border:1px solid #000;padding:3pt;vertical-align:top">{_udf_elements(cell, text)}</td>'
                         for cell in row if cell.tag.lower() == "cell"]
                rows.append("<tr>" + "".join(cells) + "</tr>")
            parts.append('<table style="border-collapse:collapse;width:100%">' + "".join(rows) + "</table>")
        elif tag in ("header", "footer", "page", "section"):
            parts.append(_udf_elements(el, text))
    return "".join(parts)


def udf_to_html(data: bytes) -> bytes:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            name = next((n for n in z.namelist() if n.lower().endswith("content.xml")), None)
            if not name:
                raise ExtraError("UDF dosyasının içinde content.xml bulunamadı.")
            xml = z.read(name)
    except zipfile.BadZipFile as exc:
        raise ExtraError("Bu dosya geçerli bir UDF (UYAP) dosyası değil.") from exc
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ExtraError("UDF içeriği okunamadı (dosya bozuk olabilir).") from exc
    content = root.find("content")
    text = content.text if content is not None and content.text else ""
    elements = root.find("elements")
    body = _udf_elements(elements, text) if elements is not None else ""
    if not body.strip():
        body = "".join(f"<p>{html.escape(line) or '&nbsp;'}</p>" for line in text.split("\n"))
    doc = ('<html><head><meta charset="utf-8"><style>body{font-family:"Times New Roman",serif;font-size:12pt}</style></head><body>'
           + body + "</body></html>")
    return doc.encode("utf-8")


# ---------------- Taranmış PDF için OCR ----------------
def pdf_text_chars(data: bytes) -> tuple[int, int]:
    import fitz
    with fitz.open(stream=data, filetype="pdf") as doc:
        return sum(len(p.get_text().strip()) for p in doc), len(doc)


def ocr_pdf_html(data: bytes, max_pages: int = 30) -> bytes:
    import fitz
    tess = shutil.which("tesseract")
    if not tess:
        raise ExtraError("Sunucuda OCR (tesseract) yok.")
    pages = []
    with fitz.open(stream=data, filetype="pdf") as doc, tempfile.TemporaryDirectory(prefix="ocr_") as tmp:
        for i, page in enumerate(doc):
            if i >= max_pages:
                break
            img = os.path.join(tmp, f"p{i}.png")
            page.get_pixmap(dpi=250, alpha=False).save(img)
            try:
                r = subprocess.run([tess, img, "stdout", "-l", "tur+eng"], capture_output=True, timeout=120)
                if r.returncode != 0:
                    r = subprocess.run([tess, img, "stdout"], capture_output=True, timeout=120)
            except subprocess.TimeoutExpired:
                continue
            txt = r.stdout.decode("utf-8", "ignore")
            paras = [re.sub(r"\s*\n\s*", " ", p).strip() for p in re.split(r"\n\s*\n", txt)]
            pages.append("".join(f"<p>{html.escape(p)}</p>" for p in paras if p))
    if not any(pages):
        raise ExtraError("Taranmış PDF'te okunabilir yazı bulunamadı.")
    body = '<p style="page-break-before:always"></p>'.join(pages)
    return f'<html><head><meta charset="utf-8"></head><body>{body}</body></html>'.encode("utf-8")


# ---------------- Excel'i sayfa genişliğine sığdır ----------------
def xlsx_fit_width(data: bytes) -> bytes:
    try:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data))
        for ws in wb.worksheets:
            ws.sheet_properties.pageSetUpPr.fitToPage = True
            ws.page_setup.fitToWidth = 1
            ws.page_setup.fitToHeight = 0
            if (ws.max_column or 0) > 7:
                ws.page_setup.orientation = "landscape"
        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()
    except Exception:
        return data


# ---------------- Resimden PDF (sayfa ayarlı) ----------------
_PAGES = {"a4": (595, 842), "letter": (612, 792)}
_MARGIN = {"yok": 0, "kucuk": 20, "buyuk": 45}


def images_to_pdf(items, open_image, size: str, orient: str, margin: str) -> bytes:
    import fitz
    from PIL import ImageOps
    doc = fitz.open()
    m = _MARGIN.get(margin, 20)
    for name, data in items:
        img = ImageOps.exif_transpose(open_image(data))
        if getattr(img, "is_animated", False):
            img.seek(0)
        img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=90)
        w, h = img.size
        if size == "orijinal":
            pw, ph = w * 72 / 150, h * 72 / 150
        else:
            pw, ph = _PAGES.get(size, _PAGES["a4"])
            land = (orient == "yatay") or (orient == "otomatik" and w > h)
            if land:
                pw, ph = ph, pw
        page = doc.new_page(width=pw, height=ph)
        box = fitz.Rect(m, m, pw - m, ph - m)
        page.insert_image(box, stream=buf.getvalue(), keep_proportion=True)
    if not len(doc):
        raise ExtraError("Resim seçilmedi.")
    out = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return out


# ---------------- EXIF / konum silme ----------------
def strip_exif(data: bytes, ext: str, open_image) -> tuple[bytes, str]:
    from PIL import ImageOps
    img = ImageOps.exif_transpose(open_image(data))
    if getattr(img, "is_animated", False):
        img.seek(0)
    dst = ext if ext in ("jpg", "png", "webp") else "jpg"
    buf = io.BytesIO()
    if dst == "png":
        img.save(buf, "PNG", optimize=True)
    else:
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        img.save(buf, "JPEG" if dst == "jpg" else "WEBP", quality=95)
    return buf.getvalue(), dst


# ---------------- ffmpeg araçları ----------------
def _ff(args, timeout=600):
    ff = shutil.which("ffmpeg")
    if not ff:
        raise ExtraError("Sunucuda ffmpeg yok.")
    try:
        subprocess.run([ff, "-y", "-hide_banner", "-loglevel", "error"] + args, check=True, timeout=timeout, capture_output=True)
    except subprocess.TimeoutExpired as exc:
        raise ExtraError("İşlem çok uzun sürdü; daha kısa bir dosya deneyin.") from exc
    except subprocess.CalledProcessError as exc:
        raise ExtraError("Dosya işlenemedi (bozuk veya desteklenmeyen biçim olabilir).") from exc


def _secs(v: str, default: float) -> float:
    v = (v or "").strip()
    if not v:
        return default
    try:
        parts = [float(x) for x in v.replace(",", ".").split(":")]
    except ValueError as exc:
        raise ExtraError("Zamanı 1:30 veya 90 biçiminde yazın.") from exc
    s = 0.0
    for p in parts:
        s = s * 60 + p
    return max(0.0, s)


def video_to_gif(data: bytes, ext: str, start: str, dur: str, width: int, fps: int) -> bytes:
    ss = _secs(start, 0)
    t = min(max(_secs(dur, 5), 0.5), 20)
    width = width if width in (240, 320, 480, 640) else 480
    fps = fps if fps in (8, 10, 12, 15) else 10
    with tempfile.TemporaryDirectory(prefix="gif_") as tmp:
        inp, out = os.path.join(tmp, "in." + (ext or "mp4")), os.path.join(tmp, "out.gif")
        Path(inp).write_bytes(data)
        _ff(["-ss", f"{ss}", "-t", f"{t}", "-i", inp, "-vf",
             f"fps={fps},scale={width}:-1:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4", out])
        return Path(out).read_bytes()


def audio_louder(data: bytes, ext: str) -> tuple[bytes, str]:
    dst = ext if ext in ("mp3", "wav", "m4a", "ogg", "flac") else "mp3"
    codec = {"mp3": ["-c:a", "libmp3lame", "-q:a", "2"], "m4a": ["-c:a", "aac", "-b:a", "192k"],
             "ogg": ["-c:a", "libvorbis", "-q:a", "5"], "flac": [], "wav": []}[dst]
    with tempfile.TemporaryDirectory(prefix="au_") as tmp:
        inp, out = os.path.join(tmp, "in." + (ext or "bin")), os.path.join(tmp, "out." + dst)
        Path(inp).write_bytes(data)
        _ff(["-i", inp, "-vn", "-af", "loudnorm=I=-14:TP=-1:LRA=11", "-ar", "44100"] + codec + [out])
        return Path(out).read_bytes(), dst


def video_rotate(data: bytes, ext: str, angle: int) -> bytes:
    vf = {90: "transpose=1", 180: "transpose=1,transpose=1", 270: "transpose=2"}.get(angle)
    if not vf:
        raise ExtraError("Açı 90, 180 veya 270 olmalı.")
    with tempfile.TemporaryDirectory(prefix="rot_") as tmp:
        inp, out = os.path.join(tmp, "in." + (ext or "mp4")), os.path.join(tmp, "out.mp4")
        Path(inp).write_bytes(data)
        _ff(["-i", inp, "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-movflags", "+faststart", "-metadata:s:v:0", "rotate=0", out], timeout=900)
        return Path(out).read_bytes()


# ---------------- PDF önizleme / sıralama ----------------
def pdf_thumbs(data: bytes, max_pages: int = 200) -> dict:
    import fitz
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ExtraError("PDF açılamadı.") from exc
    if doc.needs_pass:
        raise ExtraError("Bu PDF şifreli. Önce PDF Şifre Kaldır aracıyla açın.")
    thumbs = []
    with doc:
        n = len(doc)
        for i, page in enumerate(doc):
            if i >= max_pages:
                break
            zoom = 110 / max(page.rect.width, 1)
            pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
            thumbs.append("data:image/jpeg;base64," + base64.b64encode(pix.tobytes("jpeg", jpg_quality=60)).decode())
    return {"pages": n, "thumbs": thumbs}


def pdf_reorder(data: bytes, order: str) -> bytes:
    import fitz
    with fitz.open(stream=data, filetype="pdf") as doc:
        n = len(doc)
        try:
            seq = [int(x) - 1 for x in re.split(r"[,\s]+", order.strip()) if x]
        except ValueError as exc:
            raise ExtraError("Sayfa sırası geçersiz.") from exc
        if not seq or any(i < 0 or i >= n for i in seq):
            raise ExtraError(f"Sayfa numaraları 1 ile {n} arasında olmalı.")
        doc.select(seq)
        return doc.tobytes(garbage=3, deflate=True)


# ---------------- PDF karşılaştırma ----------------
def _doc_lines(name: str, data: bytes, lo) -> list[str]:
    ext = os.path.splitext(name)[1].lower().lstrip(".")
    if ext == "pdf":
        import fitz
        with fitz.open(stream=data, filetype="pdf") as doc:
            txt = "\n".join(p.get_text() for p in doc)
    elif ext in ("docx", "doc", "odt", "rtf"):
        txt = lo(data, ext, "txt").decode("utf-8", "ignore")
    elif ext in ("txt", "md"):
        txt = data.decode("utf-8", "ignore")
    else:
        raise ExtraError("PDF, Word veya TXT dosyası seçin.")
    return [re.sub(r"\s+", " ", ln).strip() for ln in txt.splitlines() if ln.strip()]


def compare_docs(a, b, lo) -> dict:
    la, lb = _doc_lines(a[0], a[1], lo), _doc_lines(b[0], b[1], lo)
    if not la and not lb:
        raise ExtraError("Dosyalarda karşılaştırılacak yazı yok (taranmış belge olabilir).")
    rows, added, removed = [], 0, 0
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, la, lb, autojunk=False).get_opcodes():
        if op == "equal":
            seg = la[i1:i2]
            if len(seg) > 4:
                rows += [("=", seg[0]), ("…", f"{len(seg) - 2} aynı satır"), ("=", seg[-1])]
            else:
                rows += [("=", s) for s in seg]
            continue
        if op in ("replace", "delete"):
            rows += [("-", s) for s in la[i1:i2]]; removed += i2 - i1
        if op in ("replace", "insert"):
            rows += [("+", s) for s in lb[j1:j2]]; added += j2 - j1
    ratio = difflib.SequenceMatcher(None, "\n".join(la), "\n".join(lb), autojunk=False).quick_ratio()
    return {"added": added, "removed": removed, "similarity": round(ratio * 100, 1), "rows": rows[:3000]}
