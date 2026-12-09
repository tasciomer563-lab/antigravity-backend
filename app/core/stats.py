"""Basari/hata sayaclari ve kullanici sorun bildirimleri (bellekte; kisisel veri yok, dosya adi yok)."""
import time
from collections import Counter, deque

STARTED = time.time()
ok = Counter()
fail = Counter()
last_error: dict[str, str] = {}
reports: deque = deque(maxlen=200)


def record(key: str, success: bool, err: str = "") -> None:
    key = key[:60]
    if success:
        ok[key] += 1
    else:
        fail[key] += 1
        if err:
            last_error[key] = err[:200]


def add_report(data: dict) -> None:
    allowed = ("kind", "tool", "src", "dst", "n", "code", "msg", "page")
    reports.append({"t": int(time.time()), **{k: str(data.get(k, ""))[:300] for k in allowed if data.get(k) not in (None, "")}})


def summary() -> dict:
    keys = set(ok) | set(fail)
    rows = sorted(({"is": k, "ok": ok[k], "hata": fail[k], "son_hata": last_error.get(k, "")} for k in keys),
                  key=lambda r: (-r["hata"], -r["ok"]))
    return {"calisma_suresi_saat": round((time.time() - STARTED) / 3600, 1),
            "toplam_basarili": sum(ok.values()), "toplam_hata": sum(fail.values()),
            "isler": rows, "bildirimler": list(reports)[::-1]}
