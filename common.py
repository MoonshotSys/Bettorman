"""Shared helpers: HTTP with retries, parallel map, tiny JSON cache."""
import json
import os
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
UA = {"User-Agent": "Mozilla/5.0"}


def get_json(url, retries=3, timeout=40, headers=None):
    last = None
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=headers or UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.load(r)
        except Exception as exc:  # network, 4xx/5xx, bad json
            last = exc
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{last} for {url}")


def pmap(fn, items, workers=6):
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(fn, items))


def cache_path(*parts):
    p = os.path.join(DATA, *parts)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    return p


def cache_read(*parts):
    p = os.path.join(DATA, *parts)
    if os.path.exists(p):
        try:
            with open(p) as f:
                return json.load(f)
        except Exception:
            return None
    return None


def cache_write(obj, *parts):
    p = cache_path(*parts)
    tmp = p + ".part"
    with open(tmp, "w") as f:
        json.dump(obj, f, separators=(",", ":"))
    os.replace(tmp, p)


def avg(vals):
    vals = list(vals)
    return sum(vals) / len(vals) if vals else 0.0


def r1(x):
    return round(x, 1)


def rank_teams(values):
    """values: {team: number}. Rank 1 = lowest allowed (best D), N = highest (worst D)."""
    order = sorted(values, key=lambda t: values[t])
    return {t: i + 1 for i, t in enumerate(order)}


# ---- Eastern time without zoneinfo (works on old Python versions) ----
def _nth_sunday(year, month, n):
    d = datetime(year, month, 1)
    first = d + timedelta(days=(6 - d.weekday()) % 7)
    return first + timedelta(weeks=n - 1)


def et_offset_hours(utc_naive):
    """-4 during US daylight time, else -5. DST: 2nd Sunday of March 07:00 UTC to 1st Sunday of Nov 06:00 UTC."""
    y = utc_naive.year
    start = _nth_sunday(y, 3, 2).replace(hour=7)
    end = _nth_sunday(y, 11, 1).replace(hour=6)
    return -4 if start <= utc_naive < end else -5


def to_et(dt):
    """Aware or naive-UTC datetime -> naive datetime in US Eastern."""
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt + timedelta(hours=et_offset_hours(dt))


def parse_utc(iso):
    s = iso.replace("Z", "+00:00")
    return datetime.fromisoformat(s)


def now_et_iso():
    utc = datetime.utcnow()
    off = et_offset_hours(utc)
    local = utc + timedelta(hours=off)
    return local.strftime("%Y-%m-%dT%H:%M") + f"{off:+03d}:00"


def today_et():
    """Today's date in US Eastern, regardless of the machine's own time zone (cloud runners are UTC)."""
    return to_et(datetime.utcnow()).date()


def rest_days(finals, slate, et_parts):
    """team -> full days of rest before today's game (0 = played yesterday). None when unknown."""
    from datetime import date
    out = {}
    if not slate:
        return out
    for e in slate:
        d = et_parts(e["utc"])[0]
        for t in (e["home"], e["away"]):
            prior = max((f["date"] for f in finals if t in (f["home"], f["away"]) and f["date"] < d), default=None)
            if prior:
                y1, m1, d1 = map(int, prior.split("-"))
                y2, m2, d2 = map(int, d.split("-"))
                out[t] = (date(y2, m2, d2) - date(y1, m1, d1)).days - 1
    return out
