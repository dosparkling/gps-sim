"""路線幾何：純數學，不碰裝置，方便測試。"""

from __future__ import annotations

import math
from typing import Iterator, Sequence

Point = tuple[float, float]  # (緯度, 經度)

EARTH_RADIUS_M = 6_371_000.0


def haversine_m(a: Point, b: Point) -> float:
    """兩點間的大圓距離（公尺）。"""
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    dlat, dlon = lat2 - lat1, lon2 - lon1
    h = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(h)))


def validate_point(p: Sequence[float]) -> Point:
    lat, lon = float(p[0]), float(p[1])
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"座標超出範圍：{lat}, {lon}")
    return (lat, lon)


def total_length_m(points: Sequence[Point]) -> float:
    return sum(haversine_m(points[i], points[i + 1]) for i in range(len(points) - 1))


def position_at(points: Sequence[Point], distance_m: float) -> Point:
    """沿折線走 distance_m 公尺後的位置；超過終點就回傳終點。"""
    if not points:
        raise ValueError("路線沒有任何點")
    if distance_m <= 0 or len(points) == 1:
        return points[0]
    remaining = distance_m
    for a, b in zip(points, points[1:]):
        seg = haversine_m(a, b)
        if seg > 0 and remaining <= seg:
            t = remaining / seg
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        remaining -= seg
    return points[-1]


def walk(
    points: Sequence[Point], speed_kmh: float, tick_s: float = 1.0, start_m: float = 0.0
) -> Iterator[tuple[Point, float]]:
    """每 tick_s 秒產出一個 (位置, 已走公尺數)，最後一筆一定是終點。

    start_m：從路線上已走 start_m 公尺的位置開始（用來從暫停或中斷處接續）。
    """
    if speed_kmh <= 0:
        raise ValueError("速度必須大於 0")
    if tick_s <= 0:
        raise ValueError("tick 必須大於 0")
    if len(points) < 2:
        raise ValueError("路線至少要 2 個點")
    total = total_length_m(points)
    step = speed_kmh / 3.6 * tick_s
    travelled = min(max(0.0, start_m), total)
    yield position_at(points, travelled), travelled
    while travelled < total:
        travelled = min(total, travelled + step)
        yield position_at(points, travelled), travelled
