"""純點清單：把幾個公開來源整理成同一份「地區 → 分類 → 地點」。

來源有兩種（寫在 sources.json）：
- mymaps：公開的 Google「我的地圖」KML。圖層是好幾個分類混在一起，所以分類從地點名稱的關鍵字判斷。
- talllkai：pikmin.talllkai.com 的純點資料庫。地圖頁把全部資料內嵌成一段 gzip＋base64 的 JSON，
  抓一頁就是全部，本身已有分類與縣市。
"""

from __future__ import annotations

import base64
import gzip
import json
import re
import time
import urllib.request
from pathlib import Path
from typing import Optional

from defusedxml import ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
SOURCES_FILE = ROOT / "sources.json"
CACHE_FILE = ROOT / "data" / "places.json"
KML_URL = "https://www.google.com/maps/d/kml?mid={mid}&forcekml=1"
USER_AGENT = "gps-sim/0.1 (local personal tool)"

# 分類名稱 → 會出現在地點名稱裡的關鍵字（含同義詞）
CATEGORIES: dict[str, list[str]] = {
    "🌮 塔可餅（墨西哥餐廳）": ["塔可餅", "塔可", "墨西哥"],
    "🍛 咖哩": ["咖哩"],
    "🥖 法國麵包（麵包店）": ["法國麵包", "麵包"],
    "🍣 壽司": ["壽司"],
    "☕️ 咖啡杯": ["咖啡"],
    "🍕 義式餐廳": ["義式", "披薩", "義大利麵"],
    "🍜 拉麵": ["拉麵"],
    "🍽 餐廳（廚師帽）": ["餐廳", "廚師"],
    "🍔 漢堡": ["漢堡"],
    "🥘 韓國泡菜（韓國餐廳）": ["泡菜", "韓國餐廳"],
    "🍰 甜點": ["甜點"],
    "🏖 海灘（貝殼）": ["海灘", "沙灘", "貝殼"],
    "⛰️ 山丘": ["山丘"],
    "🌲 森林": ["森林"],
    "🍀 幸運草（公園）": ["幸運草", "公園"],
    "🌉 橋樑": ["橋樑", "橋"],
    "💦 水邊": ["水邊"],
    "🏟 體育館": ["體育館"],
    "🔋 電池（電器行）": ["電池", "仙女燈", "電器行"],
    "🐘 動物園": ["動物園"],
    "🔧 五金行（工具）": ["五金", "工具"],
    "🧺 洗衣店": ["洗衣", "乾洗"],
    "🎞 電影院": ["電影院"],
    "✂️ 美容院": ["美容院", "剪刀"],
    "👕 服裝店": ["服裝", "服飾"],
    "🛒 超市": ["超市"],
    "🏪 便利商店": ["便利商店", "便利店", "超商"],
    "✉️ 郵局": ["郵局"],
    "📚 圖書館（迷你書）": ["圖書館", "迷你書"],
    "🎓 大學": ["大學"],
    "🪥 牙刷（藥局）": ["牙刷", "藥局"],
    "🏛 美術館": ["美術館"],
    "🎡 主題樂園": ["主題樂園", "遊樂園"],
    "✏️ 文具": ["文具"],
    "💄 化妝品": ["化妝品"],
    "✈️ 飛機": ["飛機", "機場"],
    "🚌 公車": ["公車"],
    "🚊 電車（車站）": ["電車", "車站"],
    "🛏 飯店": ["飯店"],
    "🎁 機場（有吊牌）": ["有吊牌"],
    "⛩️ 神社和寺廟": ["神社", "寺廟"],
    "🛣 路邊": ["路邊"],
}
OTHER = "❓ 其他"


def categorize(name: str, layer: str = "") -> str:
    """名稱裡最先出現的關鍵字決定分類；同位置取較長的關鍵字。名稱判斷不出來才看圖層名。"""
    for text in (name, layer if _single_category_layer(layer) else ""):
        best: Optional[tuple[int, int, str]] = None
        for cat, words in CATEGORIES.items():
            for w in words:
                i = text.find(w)
                if i >= 0 and (best is None or (i, -len(w)) < (best[0], best[1])):
                    best = (i, -len(w), cat)
        if best:
            return best[2]
    return OTHER


def _single_category_layer(layer: str) -> bool:
    return sum(any(w in layer for w in words) for words in CATEGORIES.values()) == 1


def is_pure(name: str) -> bool:
    """名稱或說明標了「非純點」「二分之一」「3選1」之類就不算純點。"""
    return not re.search(r"非\s*純點|不是純點|[二三四五六七八九]分之一|[0-9一二三四五六]\s*選\s*[0-9一]|1/[2-9]", name)


def _local(e) -> str:
    return e.tag.rpartition("}")[2]


def _child(e, name: str):
    return next((c for c in e if _local(c) == name), None)


def _text(e, name: str) -> str:
    c = _child(e, name)
    return (c.text or "").strip() if c is not None else ""


def parse_kml(data: bytes, region: str, source: str = "") -> list[dict]:
    root = ET.fromstring(data)
    doc = _child(root, "Document")
    if doc is None:
        raise ValueError("KML 內沒有 Document")
    places = []
    for folder in (c for c in doc.iter() if _local(c) == "Folder"):
        layer = _text(folder, "name")
        for pm in (c for c in folder if _local(c) == "Placemark"):
            point = _child(pm, "Point")
            if point is None:
                continue
            try:
                lon, lat = (float(x) for x in _text(point, "coordinates").split(",")[:2])
            except ValueError:
                continue
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                continue
            name = re.sub(r"\s+", " ", _text(pm, "name")) or "（未命名）"
            note = re.sub(r"<[^>]+>", " ", _text(pm, "description"))
            note = re.sub(r"\s+", " ", note.replace("\xa0", " ")).strip()
            places.append(
                {
                    "region": region,
                    "source": source or region,
                    "category": categorize(name, layer),
                    "name": name,
                    "note": note,
                    "pure": is_pure(name + " " + note),
                    "lat": lat,
                    "lon": lon,
                }
            )
    return places


# talllkai 的種類 → 本工具的分類。對不到的會照關鍵字判斷，再不行就用原名。
TALLLKAI_TYPES = {
    "公車站": "🚌 公車",
    "機場": "✈️ 飛機",
    "機場(有吊牌)": "🎁 機場（有吊牌）",
    "便利店": "🏪 便利商店",
    "餐廳": "🍽 餐廳（廚師帽）",
    "大學&學院": "🎓 大學",
}

# 縣市 → 地區（和「我的地圖」的範圍對齊：北北基、高雄）
REGIONS = {
    "北北基": ["臺北市", "新北市", "基隆市"],
    "桃竹苗": ["桃園市", "新竹市", "新竹縣", "苗栗縣"],
    "中彰投": ["臺中市", "彰化縣", "南投縣"],
    "雲嘉南": ["雲林縣", "嘉義市", "嘉義縣", "臺南市"],
    "高雄": ["高雄市"],
    "屏東": ["屏東縣"],
    "宜花東": ["宜蘭縣", "花蓮縣", "臺東縣", "綠島鄉"],
    "離島": ["澎湖縣", "金門縣", "連江縣"],
}
_CITY_REGION = {city: region for region, cities in REGIONS.items() for city in cities}
REGION_ORDER = [*REGIONS, "其他"]

_TALLLKAI_BLOB = re.compile(r'atob\("([^"]{1000,})"\)')


def talllkai_category(type_name: str) -> str:
    if type_name in TALLLKAI_TYPES:
        return TALLLKAI_TYPES[type_name]
    cat = categorize(type_name)
    return cat if cat != OTHER else f"📍 {type_name}"


def parse_talllkai(page: str, source: str) -> list[dict]:
    m = _TALLLKAI_BLOB.search(page)
    if not m:
        raise ValueError("talllkai 頁面格式改了，找不到內嵌的純點資料")
    blob = json.loads('"' + m.group(1) + '"')  # 還原 \u002B 這類跳脫字元
    rows = json.loads(gzip.decompress(base64.b64decode(blob)))
    places = []
    for r in rows:
        try:
            lat, lon = float(r["Lat"]), float(r["Lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        city, district = str(r.get("City") or ""), str(r.get("District") or "")
        note = [city + district, "更新 " + str(r.get("UpdateDate") or "")[:10]]
        if r.get("Good"):
            note.append(f"👍 {r['Good']}")
        places.append(
            {
                "region": _CITY_REGION.get(city, "其他"),
                "source": source,
                "category": talllkai_category(str(r.get("Type") or "")),
                "name": re.sub(r"\s+", " ", str(r.get("Name") or "")).strip() or "（未命名）",
                "note": "｜".join(x for x in note if x.strip() and x != "更新 "),
                "pure": True,  # 這個資料庫只收純點
                "lat": lat,
                "lon": lon,
            }
        )
    return places


def fetch_url(url: str, timeout: float = 30.0) -> bytes:
    if not url.startswith("https://"):
        raise ValueError(f"只接受 https 網址：{url}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — 已限定 https
        return r.read(20_000_000)


def fetch_source(src: dict) -> list[dict]:
    kind = src.get("type", "mymaps")
    if kind == "mymaps":
        return parse_kml(fetch_kml(src["mid"]), src["region"], src["name"])
    if kind == "talllkai":
        return parse_talllkai(fetch_url(src["url"]).decode("utf-8", "replace"), src["name"])
    raise ValueError(f"不認得的來源類型：{kind}")


def load_sources() -> list[dict]:
    return json.loads(SOURCES_FILE.read_text(encoding="utf-8"))


def fetch_kml(mid: str, timeout: float = 30.0) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]{10,80}", mid):
        raise ValueError(f"地圖 ID 格式不對：{mid}")
    req = urllib.request.Request(KML_URL.format(mid=mid), headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — 固定為 https://www.google.com
        return r.read(20_000_000)


def refresh() -> dict:
    """重新下載所有地圖並寫入快取。任何一份失敗就整個失敗，保留舊快取。"""
    places: list[dict] = []
    sources = []
    for src in load_sources():
        found = fetch_source(src)
        places += found
        sources.append({"name": src["name"], "count": len(found)})
    counts: dict[str, int] = {}
    for p in places:
        counts[p["region"]] = counts.get(p["region"], 0) + 1
    order = {name: i for i, name in enumerate(REGION_ORDER)}
    regions = [{"name": n, "count": c} for n, c in sorted(counts.items(), key=lambda kv: order.get(kv[0], 99))]
    result = {"updated_at": time.strftime("%Y-%m-%d %H:%M"), "regions": regions, "sources": sources, "places": places}
    CACHE_FILE.parent.mkdir(exist_ok=True)
    CACHE_FILE.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return result


def load(auto_fetch: bool = True) -> dict:
    if CACHE_FILE.exists():
        cached = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        if "sources" in cached or not auto_fetch:  # 舊版快取沒有 sources 欄位，重新下載
            return cached
    if auto_fetch:
        return refresh()
    return {"updated_at": None, "regions": [], "sources": [], "places": []}
