import asyncio
import math

import pytest
from fastapi.testclient import TestClient

from gps_sim.device import FakeDevice
from gps_sim.route import haversine_m, position_at, total_length_m, walk
from gps_sim.server import Controller, create_app

TAIPEI_101 = (25.033964, 121.564468)
TAIPEI_MAIN = (25.047924, 121.517081)


def test_haversine_known_distance():
    # 赤道上經度差 1 度 = 2πR/360
    expected = 2 * math.pi * 6_371_000 / 360
    assert haversine_m((0, 0), (0, 1)) == pytest.approx(expected, rel=1e-9)
    assert haversine_m(TAIPEI_101, TAIPEI_101) == 0
    # 台北 101 到台北車站直線約 5 公里
    assert 4_900 < haversine_m(TAIPEI_101, TAIPEI_MAIN) < 5_100


def test_position_at_endpoints_and_midpoint():
    pts = [(0.0, 0.0), (0.0, 1.0), (1.0, 1.0)]
    total = total_length_m(pts)
    assert position_at(pts, 0) == pts[0]
    assert position_at(pts, total + 999) == pts[-1]
    first = haversine_m(pts[0], pts[1])
    lat, lon = position_at(pts, first / 2)
    assert (lat, lon) == pytest.approx((0.0, 0.5))
    # 走完第一段再多走半段第二段
    lat, lon = position_at(pts, first + haversine_m(pts[1], pts[2]) / 2)
    assert (lat, lon) == pytest.approx((0.5, 1.0))


def test_position_at_skips_duplicate_points():
    pts = [(0.0, 0.0), (0.0, 0.0), (0.0, 1.0)]
    assert position_at(pts, haversine_m(pts[0], pts[2]) / 2) == pytest.approx((0.0, 0.5))


def test_walk_step_matches_speed_and_ends_at_destination():
    pts = [TAIPEI_101, TAIPEI_MAIN]
    steps = list(walk(pts, speed_kmh=36, tick_s=1.0))  # 36 km/h = 10 m/s
    assert steps[0] == (pts[0], 0.0)
    assert steps[-1][0] == pts[-1]
    assert steps[-1][1] == pytest.approx(total_length_m(pts))
    for (a, _), (b, _) in zip(steps[:-2], steps[1:-1]):
        assert haversine_m(a, b) == pytest.approx(10.0, rel=1e-3)
    assert haversine_m(steps[-2][0], steps[-1][0]) <= 10.0 + 1e-6
    assert len(steps) == math.ceil(total_length_m(pts) / 10) + 1


@pytest.mark.parametrize("pts,speed", [([TAIPEI_101], 5), ([TAIPEI_101, TAIPEI_MAIN], 0), ([TAIPEI_101, TAIPEI_MAIN], -3)])
def test_walk_rejects_bad_input(pts, speed):
    with pytest.raises(ValueError):
        list(walk(pts, speed))


def run(coro):
    return asyncio.run(coro)


def test_controller_route_runs_to_end_then_stop_clears():
    async def scenario():
        dev = FakeDevice()
        ctl = Controller(dev, tick_s=0.001)
        await ctl.connect()
        pts = [(25.0, 121.0), (25.0, 121.001), (25.001, 121.001)]
        await ctl.start_route(pts, speed_kmh=36_000, loop=False)  # 每步 10 m
        await asyncio.wait_for(ctl._task, timeout=5)
        assert ctl.route["state"] == "finished"
        assert dev.sent[0] == pts[0] and dev.sent[-1] == pts[-1]
        assert ctl.position == pts[-1]
        # 依序經過中間的轉折點附近
        assert min(haversine_m(p, pts[1]) for p in dev.sent) < 10
        await ctl.stop()
        assert dev.cleared == 1 and ctl.position is None and ctl.route is None

    run(scenario())


def test_controller_pause_resume_and_teleport_cancels_route():
    async def scenario():
        dev = FakeDevice()
        ctl = Controller(dev, tick_s=0.005)
        await ctl.connect()
        await ctl.start_route([(25.0, 121.0), (25.1, 121.0)], speed_kmh=3_600, loop=True)
        await asyncio.sleep(0.05)
        ctl.pause()
        await asyncio.sleep(0.02)
        n = len(dev.sent)
        await asyncio.sleep(0.05)
        assert len(dev.sent) == n, "暫停時不應再送座標"
        ctl.resume()
        await asyncio.sleep(0.05)
        assert len(dev.sent) > n
        await ctl.teleport((35.0, 139.0))
        assert ctl.route["state"] == "stopped" and dev.sent[-1] == (35.0, 139.0)
        n = len(dev.sent)
        await asyncio.sleep(0.03)
        assert len(dev.sent) == n, "瞬移後舊路線不應繼續"

    run(scenario())


def test_loop_reverses_instead_of_jumping_back():
    async def scenario():
        dev = FakeDevice()
        ctl = Controller(dev, tick_s=0.001)
        await ctl.connect()
        a, b = (25.0, 121.0), (25.0, 121.001)  # 約 100 m
        await ctl.start_route([a, b], speed_kmh=72_000, loop=True)  # 每步 20 m
        while ctl.route["laps"] < 2:
            await asyncio.sleep(0.002)
        await ctl._cancel_route()
        jumps = [haversine_m(p, q) for p, q in zip(dev.sent, dev.sent[1:])]
        assert max(jumps) < 21, "循環時不可出現從終點跳回起點的瞬移"

    run(scenario())


def test_api_flow_with_fake_device():
    with TestClient(create_app(FakeDevice(), tick_s=0.001)) as c:
        assert c.get("/").status_code == 200
        assert c.get("/api/status").json()["connected"] is False
        assert c.post("/api/teleport", json={"lat": 25, "lon": 121}).status_code == 409  # 未連線
        assert c.post("/api/connect").json()["connected"] is True
        assert c.post("/api/teleport", json={"lat": 25.03, "lon": 121.56}).json()["position"] == [25.03, 121.56]
        assert c.post("/api/teleport", json={"lat": 95, "lon": 0}).status_code == 422  # 超出範圍
        assert c.post("/api/route/start", json={"points": [{"lat": 25, "lon": 121}], "speed_kmh": 5}).status_code == 422
        r = c.post("/api/route/start", json={"points": [{"lat": 25, "lon": 121}, {"lat": 25.001, "lon": 121}], "speed_kmh": 5})
        assert r.json()["route"]["state"] == "running"
        s = c.post("/api/stop").json()
        assert s["position"] is None and s["route"] is None


def test_concurrent_operations_leave_no_orphan_route():
    async def scenario():
        dev = FakeDevice()
        ctl = Controller(dev, tick_s=0.002)
        await ctl.connect()
        pts = [(25.0, 121.0), (25.1, 121.0)]
        await asyncio.gather(
            ctl.start_route(pts, 3_600, True),
            ctl.start_route(pts, 3_600, True),
            ctl.teleport((35.0, 139.0)),
            ctl.start_route(pts, 3_600, True),
        )
        await ctl.stop()
        n = len(dev.sent)
        await asyncio.sleep(0.05)
        assert len(dev.sent) == n, "stop 之後不可再有任何座標送出"
        await ctl.shutdown()

    run(scenario())


def test_unexpected_error_marks_route_failed():
    class Boom(FakeDevice):
        async def set(self, lat, lon):
            if len(self.sent) >= 3:
                raise RuntimeError("boom")
            await super().set(lat, lon)

    async def scenario():
        ctl = Controller(Boom(), tick_s=0.001)
        await ctl.connect()
        await ctl.start_route([(25.0, 121.0), (25.1, 121.0)], 3_600, False)
        await asyncio.wait_for(ctl._task, timeout=5)
        assert ctl.route["state"] == "error" and "boom" in ctl.error
        await ctl.shutdown()

    run(scenario())


def test_loop_does_not_resend_turnaround_point():
    async def scenario():
        dev = FakeDevice()
        ctl = Controller(dev, tick_s=0.001)
        await ctl.connect()
        await ctl.start_route([(25.0, 121.0), (25.0, 121.001)], 72_000, True)
        while ctl.route["laps"] < 2:
            await asyncio.sleep(0.002)
        await ctl.shutdown()
        assert all(p != q for p, q in zip(dev.sent, dev.sent[1:]))

    run(scenario())


def test_walk_start_m_continues_from_offset():
    pts = [(0.0, 0.0), (0.0, 0.01), (0.01, 0.01)]
    total = total_length_m(pts)
    steps = list(walk(pts, speed_kmh=36, tick_s=1.0, start_m=total / 2))
    assert steps[0][1] == pytest.approx(total / 2)
    assert steps[0][0] == pytest.approx(position_at(pts, total / 2))
    assert steps[1][1] == pytest.approx(total / 2 + 10)
    assert steps[-1][0] == pts[-1]
    assert list(walk(pts, 36, 1.0, start_m=total * 9))[0][0] == pts[-1]


def test_resume_after_pause_continues_instead_of_restarting():
    async def scenario():
        dev = FakeDevice()
        ctl = Controller(dev, tick_s=0.002)
        await ctl.connect()
        pts = [(25.0, 121.0), (25.0, 121.01)]  # 約 1 公里
        await ctl.start_route(pts, 36_000, False)  # 每步 20 m
        await asyncio.sleep(0.05)
        ctl.pause()
        await asyncio.sleep(0.01)
        paused_at, paused_m = ctl.position, ctl.route["travelled_m"]
        assert 0 < paused_m < ctl.route["total_m"]
        dev.sent.clear()
        # 暫停後按「開始移動」＝帶著已走距離重新開始（速度可以不同）
        await ctl.start_route(pts, 18_000, False, start_m=paused_m)
        await asyncio.sleep(0.01)
        assert haversine_m(dev.sent[0], paused_at) < 0.01, "要從暫停的位置接續，不可跳回起點"
        assert haversine_m(dev.sent[0], pts[0]) > 20
        await asyncio.wait_for(ctl._task, timeout=5)
        assert ctl.route["state"] == "finished" and dev.sent[-1] == pts[-1]
        assert max(haversine_m(p, q) for p, q in zip(dev.sent, dev.sent[1:])) < 10.1
        await ctl.shutdown()

    run(scenario())


def test_resume_on_return_lap_keeps_direction():
    async def scenario():
        dev = FakeDevice()
        ctl = Controller(dev, tick_s=0.002)
        await ctl.connect()
        a, b = (25.0, 121.0), (25.0, 121.01)
        await ctl.start_route([a, b], 36_000, True, start_m=100, start_lap=1)  # 折返趟：從 b 往 a 已走 100 m
        await asyncio.sleep(0.02)
        await ctl._cancel_route()
        assert haversine_m(dev.sent[0], b) == pytest.approx(100, abs=0.5)
        assert haversine_m(dev.sent[1], a) < haversine_m(dev.sent[0], a), "折返趟要繼續往起點方向走"
        assert ctl.route["laps"] == 1
        await ctl.shutdown()

    run(scenario())


def test_api_route_start_accepts_start_m():
    with TestClient(create_app(FakeDevice(), tick_s=0.001)) as c:
        c.post("/api/connect")
        body = {"points": [{"lat": 25, "lon": 121}, {"lat": 25.01, "lon": 121}], "speed_kmh": 5, "start_m": 500}
        r = c.post("/api/route/start", json=body).json()
        assert r["route"]["travelled_m"] >= 500
        assert c.post("/api/route/start", json={**body, "start_m": -1}).status_code == 422
