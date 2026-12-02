import asyncio

import pytest
from fastapi.testclient import TestClient

from gps_sim import places, search
from gps_sim.device import FakeDevice
from gps_sim.server import create_app

KML = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2"><Document><name>測試地圖</name>
<Folder><name>🌮塔可餅 🍛咖哩</name>
  <Placemark><name>塔可餅(06 11已確認是純點)</name><Point><coordinates>121.6364753,25.0586432,0</coordinates></Point></Placemark>
  <Placemark><name>塔可餅 二分之一 電池仙女燈+塔可餅</name><description><![CDATA[巷口<br>右轉]]></description><Point><coordinates>
    121.5284388,25.1134689,0</coordinates></Point></Placemark>
  <Placemark><name>一條線</name><LineString><coordinates>121,25,0 122,26,0</coordinates></LineString></Placemark>
  <Placemark><name>壞座標</name><Point><coordinates>abc</coordinates></Point></Placemark>
</Folder>
<Folder><name>路邊</name>
  <Placemark><name>（05 01已確認是純點）</name><Point><coordinates>121.5,25.0,0</coordinates></Point></Placemark>
</Folder></Document></kml>""".encode()


@pytest.mark.parametrize(
    "name,expected",
    [
        ("塔可餅(06 11已確認是純點)", "🌮 塔可餅（墨西哥餐廳）"),
        ("義式餐廳（05 15已確認是純點）", "🍕 義式餐廳"),  # 不可被「餐廳」搶走
        ("披薩 義大利麵（06 23已確認是純點）", "🍕 義式餐廳"),
        ("咖啡杯 非純點 餐廳+咖啡杯 07 06確認", "☕️ 咖啡杯"),  # 以最先出現的為準
        ("（建議不要開車）塔可餅 二分之一（非純點）餐廳+塔可餅", "🌮 塔可餅（墨西哥餐廳）"),
        ("迷你書（07 05已確認是純點）", "📚 圖書館（迷你書）"),
        ("皮克敏pikmin-森林純點（要靠機車停車場位置）", "🌲 森林"),
        ("海灘 貝殼（05 01已確認是純點）", "🏖 海灘（貝殼）"),
        ("工具（06 17已確認是純點）", "🔧 五金行（工具）"),
        ("便利商店（03 04確認是純點）", "🏪 便利商店"),
        ("看不出來的名字", places.OTHER),
    ],
)
def test_categorize(name, expected):
    assert places.categorize(name) == expected


def test_categorize_falls_back_to_single_category_layer_only():
    assert places.categorize("（05 01已確認是純點）", "路邊") == "🛣 路邊"
    assert places.categorize("（05 01已確認是純點）", "🌮塔可餅 🍛咖哩") == places.OTHER


@pytest.mark.parametrize(
    "text,pure",
    [
        ("塔可餅(06 11已確認是純點)", True),
        ("塔可餅 二分之一 電池仙女燈+塔可餅", False),
        ("塔可餅（非純點）六分之一機率", False),
        ("美術館 (非純點) 3選1 07 07已確認", False),
        ("郵局 掃不到要從開遊戲（05 01已確認是純點）", True),
    ],
)
def test_is_pure(text, pure):
    assert places.is_pure(text) is pure


def test_parse_kml():
    got = places.parse_kml(KML, "測試")
    assert [p["name"] for p in got] == ["塔可餅(06 11已確認是純點)", "塔可餅 二分之一 電池仙女燈+塔可餅", "（05 01已確認是純點）"]
    assert (got[0]["lat"], got[0]["lon"]) == (25.0586432, 121.6364753)  # KML 是「經度,緯度」
    assert got[0]["pure"] and not got[1]["pure"]
    assert got[1]["note"] == "巷口 右轉"
    assert got[2]["category"] == "🛣 路邊" and all(p["region"] == "測試" for p in got)


def test_fetch_kml_rejects_bad_id():
    with pytest.raises(ValueError):
        places.fetch_kml("../../etc/passwd")


def test_parse_coords():
    assert search.parse_coords("25.0330, 121.5654") == (25.0330, 121.5654)
    assert search.parse_coords("46.270563，361.011257") == pytest.approx((46.270563, 1.011257))
    assert search.parse_coords("-33.86 151.21") == (-33.86, 151.21)
    assert search.parse_coords("法國迪士尼") is None
    assert search.parse_coords("95, 10") is None
    assert search.parse_coords("台北 101") is None


def test_search_uses_cache_and_skips_network_for_coords(monkeypatch):
    monkeypatch.setattr(search, "MIN_INTERVAL_S", 0)
    search._cache.clear()
    calls = []

    def fake(q, limit):
        calls.append(q)
        return [{"name": "巴黎迪士尼樂園", "address": "法國", "lat": 48.87, "lon": 2.774}]

    async def scenario():
        assert (await search.search("25.03, 121.56", fetch=fake))[0]["address"] == "座標"
        assert await search.search("   ", fetch=fake) == []
        a = await search.search("法國迪士尼", fetch=fake)
        b = await search.search(" 法國迪士尼 ", fetch=fake)
        assert a == b and a[0]["lat"] == 48.87

    asyncio.run(scenario())
    assert calls == ["法國迪士尼"]


def test_api_places_and_search(monkeypatch, tmp_path):
    monkeypatch.setattr(places, "CACHE_FILE", tmp_path / "data" / "places.json")
    monkeypatch.setattr(places, "load_sources", lambda: [{"name": "測試地圖", "region": "測試", "mid": "x" * 20}])
    monkeypatch.setattr(places, "fetch_kml", lambda mid: KML)
    with TestClient(create_app(FakeDevice())) as c:
        r = c.get("/api/places").json()
        assert len(r["places"]) == 3 and r["regions"] == [{"name": "測試", "count": 3}]
        assert r["sources"] == [{"name": "測試地圖", "count": 3}] and r["places"][0]["source"] == "測試地圖"
        assert (tmp_path / "data" / "places.json").exists()
        assert len(c.post("/api/places/refresh").json()["places"]) == 3
        assert c.get("/api/search", params={"q": "25.03, 121.56"}).json()["results"][0]["lat"] == 25.03
        assert c.get("/api/search", params={"q": "x" * 201}).status_code == 422

        def boom(mid):
            raise OSError("no network")

        monkeypatch.setattr(places, "fetch_kml", boom)
        assert c.post("/api/places/refresh").status_code == 502
        assert len(c.get("/api/places").json()["places"]) == 3  # 下載失敗時舊資料還在


def _talllkai_page(rows):
    import base64, gzip, json

    blob = base64.b64encode(gzip.compress(json.dumps(rows).encode())).decode().replace("+", "\\u002B")
    return '<script>const b = Uint8Array.from(atob("' + blob + '"), c => c.charCodeAt(0));</script>'


def test_parse_talllkai():
    rows = [
        {"Id": 1, "Name": "台3丙線1197-1", "Lat": 23.814006, "Lon": 120.732973, "Type": "郵局", "City": "南投縣",
         "District": "竹山鎮", "Good": 0, "UserName": "某玩家", "UpdateDate": "2026-11-25T14:23:39.287"},
        {"Id": 2, "Name": " 某路口 ", "Lat": 25.03, "Lon": 121.56, "Type": "墨西哥餐廳", "City": "臺北市",
         "District": "信義區", "Good": 7, "UserName": "", "UpdateDate": "2026-11-26T00:00:00"},
        {"Id": 3, "Name": "橫濱市", "Lat": 35.44, "Lon": 139.63, "Type": "全新種類", "City": "", "District": "", "Good": 0},
        {"Id": 4, "Name": "壞資料", "Lat": None, "Lon": 1, "Type": "郵局"},
    ] + [{"Id": 100 + i, "Name": f"填充{i}", "Lat": 24.0, "Lon": 121.0, "Type": "公車站", "City": "高雄市"} for i in range(60)]
    got = places.parse_talllkai(_talllkai_page(rows), "T")
    assert len(got) == 63
    a, b, c = got[:3]
    assert (a["category"], a["region"], a["lat"], a["lon"]) == ("✉️ 郵局", "中彰投", 23.814006, 120.732973)
    assert a["note"] == "南投縣竹山鎮｜更新 2026-11-25" and a["pure"] and a["source"] == "T"
    assert (b["category"], b["region"], b["name"]) == ("🌮 塔可餅（墨西哥餐廳）", "北北基", "某路口")
    assert b["note"].endswith("👍 7")
    assert (c["category"], c["region"]) == ("📍 全新種類", "其他")
    assert got[3]["category"] == "🚌 公車" and got[3]["region"] == "高雄"
    assert all("UserName" not in p and "某玩家" not in str(p) for p in got)  # 不保留投稿者暱稱


def test_parse_talllkai_format_change_is_reported():
    with pytest.raises(ValueError, match="格式改了"):
        places.parse_talllkai("<html>沒有資料</html>", "T")


def test_every_talllkai_region_city_is_unique():
    cities = [c for cs in places.REGIONS.values() for c in cs]
    assert len(cities) == len(set(cities))


def test_fetch_url_requires_https():
    with pytest.raises(ValueError):
        places.fetch_url("file:///etc/passwd")
