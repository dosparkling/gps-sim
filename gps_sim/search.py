"""地點搜尋：把文字（例：法國迪士尼）換成經緯度。

用 OpenStreetMap 的 Nominatim（免費、免金鑰）。它的使用規範是每秒最多 1 次、
要帶可辨識的 User-Agent，所以這裡會排隊限速並快取結果。
"""

from __future__ import annotations

import asyncio
import json
import re
import time
import urllib.parse
import urllib.request
from typing import Optional

NOMINATIM = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "gps-sim/0.1 (local personal tool)"
MIN_INTERVAL_S = 1.1

_COORD = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*[,，\s]\s*(-?\d+(?:\.\d+)?)\s*$")
_cache: dict[str, list[dict]] = {}
_lock = asyncio.Lock()
_last_call = 0.0


def wrap_lon(lon: float) -> float:
    return lon if -180 <= lon <= 180 else (lon + 180) % 360 - 180  # 範圍內不動，避免浮點誤差


def parse_coords(q: str) -> Optional[tuple[float, float]]:
    """「緯度, 經度」就直接用，不必上網查。經度超過 ±180 會折回。"""
    m = _COORD.match(q)
    if not m:
        return None
    lat, lon = float(m.group(1)), float(m.group(2))
    if abs(lat) > 90 or abs(lon) > 540:
        return None
    return lat, wrap_lon(lon)


def _fetch(q: str, limit: int) -> list[dict]:
    params = urllib.parse.urlencode({"q": q, "format": "jsonv2", "limit": limit, "accept-language": "zh-TW,zh,en"})
    req = urllib.request.Request(f"{NOMINATIM}?{params}", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=15) as r:  # noqa: S310 — 固定網址
        rows = json.loads(r.read(2_000_000))
    out = []
    for row in rows:
        try:
            lat, lon = float(row["lat"]), float(row["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        full = str(row.get("display_name", ""))
        name, _, rest = full.partition(", ")
        out.append({"name": str(row.get("name") or name), "address": rest, "lat": lat, "lon": wrap_lon(lon)})
    return out


async def search(q: str, limit: int = 6, fetch=_fetch) -> list[dict]:
    global _last_call
    q = q.strip()
    if not q:
        return []
    coords = parse_coords(q)
    if coords:
        return [{"name": f"{coords[0]:.6f}, {coords[1]:.6f}", "address": "座標", "lat": coords[0], "lon": coords[1]}]
    if q in _cache:
        return _cache[q]
    async with _lock:
        wait = MIN_INTERVAL_S - (time.monotonic() - _last_call)
        if wait > 0:
            await asyncio.sleep(wait)
        try:
            results = await asyncio.to_thread(fetch, q, limit)
        finally:
            _last_call = time.monotonic()
    if len(_cache) > 200:
        _cache.clear()
    _cache[q] = results
    return results
