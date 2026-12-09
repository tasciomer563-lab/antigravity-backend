"""Tek kaynak: hangi bicim hangi bicime cevrilebilir. Hem API hem SEO sayfa ureticisi kullanir (bagimlilik yok)."""

# kod: (ad, kategori, aciklama)
FORMATS: dict[str, tuple[str, str, str]] = {
    # Belgeler
    "udf": ("UDF (UYAP)", "belge", "UYAP Doküman Editörü'nün dilekçe ve mahkeme belgeleri için kullandığı biçim; yalnızca UYAP editörüyle açılır."),
    "pdf": ("PDF", "belge", "Adobe'nin geliştirdiği, her cihazda aynı görünen sabit düzenli belge biçimi."),
    "docx": ("Word (DOCX)", "belge", "Microsoft Word'ün 2007'den beri kullandığı düzenlenebilir belge biçimi."),
    "doc": ("Word 97-2003 (DOC)", "belge", "Microsoft Word'ün eski ikili belge biçimi."),
    "odt": ("OpenDocument Metin (ODT)", "belge", "LibreOffice ve OpenOffice'in açık kaynak belge biçimi."),
    "rtf": ("Zengin Metin (RTF)", "belge", "Neredeyse her kelime işlemcinin açabildiği basit biçimli metin."),
    "txt": ("Düz Metin (TXT)", "belge", "Biçimlendirme içermeyen saf yazı dosyası."),
    "html": ("Web Sayfası (HTML)", "belge", "Tarayıcıların gösterdiği web sayfası biçimi."),
    "md": ("Markdown (MD)", "belge", "Geliştiricilerin sevdiği sade işaretleme dili."),
    "epub": ("E-Kitap (EPUB)", "belge", "E-kitap okuyucularının standart biçimi."),
    # Tablolar
    "xlsx": ("Excel (XLSX)", "tablo", "Microsoft Excel'in modern çalışma kitabı biçimi."),
    "xls": ("Excel 97-2003 (XLS)", "tablo", "Excel'in eski çalışma kitabı biçimi."),
    "ods": ("OpenDocument Tablo (ODS)", "tablo", "LibreOffice Calc'ın açık kaynak tablo biçimi."),
    "csv": ("CSV", "tablo", "Virgülle ayrılmış değerler; her programın okuyabildiği tablo verisi."),
    # Sunumlar
    "pptx": ("PowerPoint (PPTX)", "sunum", "Microsoft PowerPoint'in modern sunum biçimi."),
    "ppt": ("PowerPoint 97-2003 (PPT)", "sunum", "PowerPoint'in eski sunum biçimi."),
    "odp": ("OpenDocument Sunum (ODP)", "sunum", "LibreOffice Impress'in açık kaynak sunum biçimi."),
    # Resimler
    "jpg": ("JPG", "resim", "Fotoğraflar için en yaygın, küçük boyutlu resim biçimi."),
    "png": ("PNG", "resim", "Kayıpsız, şeffaflık destekleyen resim biçimi."),
    "webp": ("WEBP", "resim", "Google'ın web için geliştirdiği küçük boyutlu resim biçimi."),
    "gif": ("GIF", "resim", "Basit animasyonları destekleyen eski resim biçimi."),
    "bmp": ("BMP", "resim", "Sıkıştırmasız Windows resim biçimi."),
    "tiff": ("TIFF", "resim", "Baskı ve taramada kullanılan yüksek kaliteli resim biçimi."),
    "ico": ("ICO", "resim", "Windows ve web sitesi simgeleri (favicon) için resim biçimi."),
    "heic": ("HEIC", "resim", "iPhone'ların fotoğraf kaydettiği yüksek verimli resim biçimi."),
    "avif": ("AVIF", "resim", "Yeni nesil, çok küçük boyutlu web resim biçimi."),
    # Ses
    "mp3": ("MP3", "ses", "Her cihazda çalan en yaygın ses biçimi."),
    "wav": ("WAV", "ses", "Sıkıştırmasız, stüdyo kalitesinde ses biçimi."),
    "m4a": ("M4A", "ses", "Apple cihazlarının kullandığı AAC tabanlı ses biçimi."),
    "aac": ("AAC", "ses", "MP3'ten verimli, yaygın ses kodlaması."),
    "ogg": ("OGG", "ses", "Açık kaynak Vorbis ses biçimi."),
    "flac": ("FLAC", "ses", "Kayıpsız sıkıştırılmış yüksek kaliteli ses biçimi."),
    "opus": ("OPUS", "ses", "WhatsApp ve konuşma kayıtlarında kullanılan verimli ses biçimi."),
    "wma": ("WMA", "ses", "Windows Media ses biçimi."),
    # Video
    "mp4": ("MP4", "video", "Her cihazda oynayan en yaygın video biçimi."),
    "webm": ("WEBM", "video", "Web için açık kaynak video biçimi."),
    "mkv": ("MKV", "video", "Çok sayıda ses ve altyazı izi taşıyabilen video kabı."),
    "avi": ("AVI", "video", "Windows'un eski ve yaygın video biçimi."),
    "mov": ("MOV", "video", "Apple QuickTime ve iPhone video biçimi."),
    "flv": ("FLV", "video", "Eski Flash video biçimi."),
    "wmv": ("WMV", "video", "Windows Media video biçimi."),
    "3gp": ("3GP", "video", "Eski cep telefonlarının video biçimi."),
}

CATEGORY_NAMES = {"belge": "Belge", "tablo": "Tablo", "sunum": "Sunum", "resim": "Resim", "ses": "Ses", "video": "Video"}

_DOC_OUT = ["pdf", "docx", "doc", "odt", "rtf", "txt", "html", "epub", "jpg", "png"]
_SHEET_OUT = ["pdf", "xlsx", "xls", "ods", "csv", "html", "jpg", "png"]
_SLIDE_OUT = ["pdf", "pptx", "ppt", "odp", "jpg", "png"]
_IMG_OUT = ["jpg", "png", "webp", "gif", "bmp", "tiff", "ico", "avif", "pdf"]
_AUDIO_OUT = ["mp3", "wav", "m4a", "aac", "ogg", "flac", "opus"]
_VIDEO_OUT = ["mp4", "webm", "mkv", "avi", "mov", "gif"] + _AUDIO_OUT


def targets_for(src: str) -> list[str]:
    cat = FORMATS.get(src, ("", "", ""))[1]
    if src == "pdf":
        out = ["docx", "odt", "rtf", "txt", "html", "md", "xlsx", "pptx", "jpg", "png", "webp", "epub"]
    elif src in ("txt", "md", "html"):
        out = _DOC_OUT + (["md"] if src != "md" else [])
    elif src == "udf":
        out = ["pdf", "docx", "odt", "rtf", "txt", "html"]
    elif src == "epub":
        out = []
    elif cat == "belge":
        out = _DOC_OUT
    elif cat == "tablo":
        out = _SHEET_OUT
    elif cat == "sunum":
        out = _SLIDE_OUT
    elif cat == "resim":
        out = _IMG_OUT
    elif cat == "ses":
        out = _AUDIO_OUT
    elif cat == "video":
        out = _VIDEO_OUT
    else:
        out = []
    return [t for t in dict.fromkeys(out) if t != src]


INPUT_ALIASES = {"jpeg": "jpg", "tif": "tiff", "heif": "heic", "htm": "html", "markdown": "md", "oga": "ogg", "m4v": "mp4", "xlsm": "xlsx"}
