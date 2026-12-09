"""Ucretsiz sunucuyu korumak icin: ayni anda calisan agir is siniri + IP basina istek siniri."""
import asyncio
import os
import time
from collections import defaultdict, deque

from fastapi import Request
from fastapi.responses import JSONResponse

HEAVY_PREFIXES = ("/api/convert", "/api/tools", "/api/document/ocr")
CONCURRENCY = int(os.getenv("HEAVY_CONCURRENCY", "2"))   # 512 MB bellekte ayni anda 2 donusum
QUEUE_WAIT = int(os.getenv("HEAVY_QUEUE_WAIT", "120"))    # sirada en fazla bu kadar saniye bekler
RATE_PER_MIN = int(os.getenv("RATE_PER_MIN", "20"))       # IP basina dakikada en fazla istek

_sem = asyncio.Semaphore(CONCURRENCY)
_hits: dict[str, deque] = defaultdict(deque)
_waiting = 0


def _ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    return fwd.split(",")[0].strip() if fwd else (request.client.host if request.client else "?")


def _cors(resp: JSONResponse) -> JSONResponse:
    resp.headers["Access-Control-Allow-Origin"] = "*"
    return resp


async def limit_heavy(request: Request, call_next):
    global _waiting
    if request.method != "POST" or not request.url.path.startswith(HEAVY_PREFIXES):
        return await call_next(request)

    now = time.monotonic()
    q = _hits[_ip(request)]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= RATE_PER_MIN:
        return _cors(JSONResponse({"detail": "Çok fazla istek gönderdiniz. Lütfen bir dakika sonra tekrar deneyin."}, 429))
    q.append(now)
    if len(_hits) > 5000:  # bellek sizmasin
        for k in [k for k, v in _hits.items() if not v or now - v[-1] > 60]:
            _hits.pop(k, None)

    _waiting += 1
    try:
        await asyncio.wait_for(_sem.acquire(), timeout=QUEUE_WAIT)
    except asyncio.TimeoutError:
        return _cors(JSONResponse({"detail": "Sunucu şu an çok yoğun. Lütfen birkaç dakika sonra tekrar deneyin."}, 503))
    finally:
        _waiting -= 1
    try:
        resp = await call_next(request)
        if request.url.path.startswith("/api/tools/"):
            from app.core import stats
            stats.record("arac:" + request.url.path.rsplit("/", 1)[-1], resp.status_code < 400, f"HTTP {resp.status_code}")
        return resp
    finally:
        _sem.release()


def queue_status() -> dict:
    return {"busy": CONCURRENCY - _sem._value, "waiting": _waiting, "slots": CONCURRENCY}
