import os
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from app.api.routes_document import router as document_router
from app.api.routes_any import router as any_router
from app.api.routes_tools import router as tools_router
from app.api.routes_media import router as media_router
from app.api.routes_audio import router as audio_router
from app.core.limits import limit_heavy, queue_status
from app.core.i18n import translate
from app.core import stats
from fastapi import Body

import os as _os
if _os.getenv("SENTRY_DSN"):
    try:
        import sentry_sdk
        sentry_sdk.init(dsn=_os.environ["SENTRY_DSN"], traces_sample_rate=0.0, send_default_pii=False)
    except Exception:
        pass

app = FastAPI(
    title="Öğrenci & Üretkenlik Asistanı API",
    description="VisionKit PDF/Word, yt-dlp Medya/MP3/Kapak, FFmpeg Video Küçültücü ve Whisper AI Sesli Ders/Toplantı Servisi",
    version="2.5.0",
)

app.middleware("http")(limit_heavy)  # CORS'tan once eklenir, boylece CORS disarida kalir
app.middleware("http")(translate)  # ?lang=en ise hata mesajlari Ingilizce

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=[
        "X-Supabase-Url",
        "X-File-Size-Mb",
        "Content-Disposition",
        "Content-Length",
        "X-Original-Size-Bytes",
        "X-Compressed-Size-Bytes",
        "X-Video-Title",
    ],
)

app.include_router(document_router, prefix="/api/document", tags=["Document Hub"])
app.include_router(any_router, prefix="/api/convert", tags=["Universal Converter"])
app.include_router(tools_router, prefix="/api/tools", tags=["Tools"])
app.include_router(media_router, prefix="/api/media", tags=["Media Downloader"])
app.include_router(audio_router, prefix="/api/audio", tags=["Whisper Audio Assistant"])


@app.post("/api/report")
async def report(data: dict = Body(...)):
    stats.add_report(data if isinstance(data, dict) else {})
    return {"ok": True}


@app.get("/api/stats")
async def get_stats():
    return stats.summary()


@app.get("/health")
async def health_check():
    import shutil

    raw_cookies = os.getenv("YT_COOKIES", "")
    return {
        "status": "ok",
        "version": "2.5.0",
        "build": "2026-11-12-student-super-suite",
        "yt_cookies_set": bool(raw_cookies.strip()),
        "yt_cookies_lines": len(raw_cookies.replace(chr(92) + "n", chr(10)).splitlines()),
        "yt_cookies_has_header": raw_cookies.lstrip().startswith("# Netscape") or raw_cookies.lstrip().startswith("# HTTP"),
        "deno": bool(shutil.which("deno")),
        "node": bool(shutil.which("node")),
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "queue": queue_status(),
    }


# Yerel kullanim: WEB_DIR (Flutter web build klasoru) verilirse arayuz da bu sunucudan sunulur
_web_dir = os.getenv("WEB_DIR", "").strip() or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
if _web_dir and os.path.isdir(_web_dir):
    app.mount("/", StaticFiles(directory=_web_dir, html=True), name="web")
