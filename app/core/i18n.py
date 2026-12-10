"""English error messages for requests sent with ?lang=en (the /en/ site)."""
import json
import re

from starlette.responses import Response

_RAW = [
    (r"Bu dönüşüm için sunucuda LibreOffice gerekli\.", "LibreOffice is required on the server for this conversion."),
    (r"Dönüşüm zaman aşımına uğradı\.", "The conversion timed out."),
    (r"LibreOffice dosyayı çeviremedi\.", "The file could not be converted."),
    (r"Çıktı üretilemedi \(dosya bozuk veya desteklenmiyor olabilir\)\.", "No output was produced (the file may be damaged or unsupported)."),
    (r"Resim açılamadı\.", "The image could not be opened."),
    (r"PDF'te sayfa yok\.", "The PDF has no pages."),
    (r"Sunucuda ffmpeg yok\.", "Media processing is not available on the server."),
    (r"Dönüşüm çok uzun sürdü; daha kısa bir dosya deneyin\.", "The conversion took too long; try a shorter file."),
    (r"ffmpeg hatası: .*", "The media file could not be processed (it may be damaged or unsupported)."),
    (r"\.(.+) biçimi desteklenmiyor\.", r".\1 files are not supported."),
    (r"(.+) → (\S+) dönüşümü yok\. Seçenekler: (.*)", r"\1 → \2 is not available. Options: \3"),
    (r"Bu PDF şifreli\. Şifresini biliyorsanız önce PDF Şifre Kaldır aracıyla açın, sonra tekrar çevirin\.",
     "This PDF is password protected. If you know the password, remove it with the Unlock PDF tool first, then convert again."),
    (r"Dosya boş\.", "The file is empty."),
    (r"Dosya en fazla 60 MB olabilir\.", "Files can be up to 60 MB."),
    (r"Dönüştürme başarısız: (.*)", r"Conversion failed: \1"),
    (r"Tek seferde en fazla 30 dosya çevrilebilir\.", "Up to 30 files can be converted at once."),
    (r"Dosyaların toplamı en fazla 60 MB olabilir\.", "Files can be up to 60 MB in total."),
    (r"Dosya seçilmedi\.", "No file selected."),
    (r"Hiçbir dosya çevrilemedi\. ?(.*)", r"None of the files could be converted. \1"),
    (r"Sayfa aralığı anlaşılmadı: '(.*)'\. Örnek: 1-3,5", r"Couldn't understand the page range '\1'. Example: 1-3,5"),
    (r"Geçerli sayfa yok \(PDF (\d+) sayfa\)\.", r"No valid pages (the PDF has \1 pages)."),
    (r"Genişlik veya yükseklik girin\.", "Enter a width or height."),
    (r"Video çok uzun; daha kısa bir video deneyin\.", "The video is too long; try a shorter one."),
    (r"Video sıkıştırılamadı\.", "The video could not be compressed."),
    (r"Bu PDF şifreli\. Doğru şifreyi girin\.", "This PDF is password protected. Enter the correct password."),
    (r"Silinecek sayfaları yazın\. Örnek: 2,5-7", "Enter the pages to delete. Example: 2,5-7"),
    (r"Tüm sayfalar silinemez; en az bir sayfa kalmalı\.", "You can't delete every page; at least one must remain."),
    (r"Filigran yazısını girin\.", "Enter the watermark text."),
    (r"Şifre en az 4 karakter olmalı\.", "The password must be at least 4 characters."),
    (r"Bu PDF zaten şifresiz\.", "This PDF has no password."),
    (r"Şifre yanlış\. Bu araç yalnızca şifresini bildiğiniz PDF'ler içindir\.", "Wrong password. This tool only works for PDFs whose password you know."),
    (r"Bu PDF'te çıkarılabilecek resim bulunamadı\.", "No images were found in this PDF."),
    (r"Zaman biçimi anlaşılmadı: '(.*)'\. Örnek: 1:30 veya 0:01:30", r"Couldn't understand the time '\1'. Example: 1:30 or 0:01:30"),
    (r"Bitiş zamanı başlangıçtan sonra olmalı\.", "The end time must be after the start time."),
    (r"Dosya işlenemedi \(bozuk veya desteklenmeyen biçim olabilir\)\.", "The file could not be processed (it may be damaged or unsupported)."),
    (r"Dosya işlenemedi\.", "The file could not be processed."),
    (r"İşlem çok uzun sürdü; daha kısa bir dosya deneyin\.", "Processing took too long; try a shorter file."),
    (r"İşlem çok uzun sürdü\.", "Processing took too long."),
    (r"QR koda dönüştürülecek metni veya bağlantıyı yazın\.", "Type the text or link for the QR code."),
    (r"Metin çok uzun \(en fazla 1500 karakter\)\.", "The text is too long (max 1500 characters)."),
    (r"Toplam boyut en fazla 60 MB olabilir\.", "Total size can be up to 60 MB."),
    (r"Böyle bir araç yok\.", "This tool doesn't exist."),
    (r"Lütfen bir PDF dosyası seçin\.", "Please choose a PDF file."),
    (r"Karşılaştırmak için iki dosya seçin\.", "Choose two files to compare."),
    (r"Almak istediğiniz sayfaları seçin veya yazın \(örn\. 2,5-7\)\.", "Select or type the pages you want (e.g. 2,5-7)."),
    (r"İşlem başarısız: (.*)", r"Processing failed: \1"),
    (r"Sunucuda OCR \(tesseract\) yok\.", "Text recognition is not available on the server."),
    (r"Taranmış PDF'te okunabilir yazı bulunamadı\.", "No readable text was found in the scanned PDF."),
    (r"Resim seçilmedi\.", "No image selected."),
    (r"Zamanı 1:30 veya 90 biçiminde yazın\.", "Write the time as 1:30 or 90."),
    (r"Açı 90, 180 veya 270 olmalı\.", "The angle must be 90, 180 or 270."),
    (r"PDF açılamadı\.", "The PDF could not be opened."),
    (r"Bu PDF şifreli\. Önce PDF Şifre Kaldır aracıyla açın\.", "This PDF is password protected. Unlock it with the Unlock PDF tool first."),
    (r"Sayfa sırası geçersiz\.", "Invalid page order."),
    (r"Sayfa numaraları 1 ile (\d+) arasında olmalı\.", r"Page numbers must be between 1 and \1."),
    (r"PDF, Word veya TXT dosyası seçin\.", "Choose a PDF, Word or TXT file."),
    (r"Dosyalarda karşılaştırılacak yazı yok \(taranmış belge olabilir\)\.", "The files contain no text to compare (they may be scans)."),
    (r"Çok fazla istek gönderdiniz\. Lütfen bir dakika sonra tekrar deneyin\.", "Too many requests. Please try again in a minute."),
    (r"Sunucu şu an çok yoğun\. Lütfen birkaç dakika sonra tekrar deneyin\.", "The server is very busy right now. Please try again in a few minutes."),
    (r"Bu dosya geçerli bir UDF \(UYAP\) dosyası değil\.", "This is not a valid UDF file."),
    (r"(\d+) aynı satır", r"\1 identical lines"),
]
_PATTERNS = [(re.compile("^" + a + "$"), b) for a, b in _RAW]
_INLINE = [(re.compile(r"(\d+) aynı satır"), r"\1 identical lines")]


def to_en(msg: str) -> str:
    for rx, rep in _PATTERNS:
        if rx.match(msg):
            return rx.sub(rep, msg)
    return msg


def _walk(v):
    if isinstance(v, str):
        return to_en(v)
    if isinstance(v, list):
        return [_walk(x) for x in v]
    if isinstance(v, dict):
        return {k: _walk(x) for k, x in v.items()}
    return v


async def translate(request, call_next):
    resp = await call_next(request)
    if request.query_params.get("lang") != "en" or "application/json" not in resp.headers.get("content-type", ""):
        return resp
    body = b"".join([chunk async for chunk in resp.body_iterator])
    try:
        data = json.dumps(_walk(json.loads(body)), ensure_ascii=False).encode("utf-8")
    except ValueError:
        data = body
    headers = {k: v for k, v in resp.headers.items() if k.lower() != "content-length"}
    return Response(content=data, status_code=resp.status_code, headers=headers, media_type="application/json")
