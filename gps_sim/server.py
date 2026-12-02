"""本機網頁介面的後端。只聽 127.0.0.1。"""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import places, search as geo
from .device import Device, DeviceError, FakeDevice
from .route import Point, total_length_m, validate_point, walk

STATIC = Path(__file__).parent / "static"
TICK_S = 1.0


class Controller:
    """把「裝置」與「正在跑的路線」包在一起的狀態機。"""

    def __init__(self, device, tick_s: float = TICK_S) -> None:
        self.device = device
        self.tick_s = tick_s
        self.position: Optional[Point] = None  # 目前送給手機的模擬位置；None＝真實定位
        self.error: Optional[str] = None
        self.route: Optional[dict] = None
        self._task: Optional[asyncio.Task] = None
        self._resume = asyncio.Event()
        self._resume.set()
        # 所有會改變「誰在送座標」的操作都要排隊，否則連點會留下沒人管的路線 task
        self._op = asyncio.Lock()
        self._keepalive: Optional[asyncio.Task] = None

    def status(self) -> dict:
        return {
            "connected": self.device.connected,
            "device": self.device.info,
            "position": self.position,
            "route": self.route,
            "error": self.error,
        }

    async def connect(self) -> None:
        async with self._op:
            self.error = None
            await self.device.connect()
            if self._keepalive is None or self._keepalive.done():
                self._keepalive = asyncio.create_task(self._keep_alive())

    async def teleport(self, point: Point) -> None:
        async with self._op:
            await self._cancel_route()
            await self._send(point)

    async def start_route(
        self, points: list[Point], speed_kmh: float, loop: bool, start_m: float = 0.0, start_lap: int = 0
    ) -> None:
        """start_m／start_lap：從第 start_lap 趟已走 start_m 公尺處接續（單數趟＝折返方向）。"""
        async with self._op:
            await self._cancel_route()
            if not self.device.connected:
                raise DeviceError("尚未連線 iPhone")
            self._begin_route(points, speed_kmh, loop, start_m, start_lap)

    def _begin_route(self, points: list[Point], speed_kmh: float, loop: bool, start_m: float, start_lap: int) -> None:
        self.error = None
        total = total_length_m(points)
        start_m = min(max(0.0, start_m), total)
        if not loop:
            start_lap = 0
        self.route = {
            "state": "running",
            "points": points,
            "speed_kmh": speed_kmh,
            "loop": loop,
            "total_m": total,
            "travelled_m": start_m,
            "laps": start_lap,
        }
        self._resume.set()
        self._task = asyncio.create_task(self._run(points, speed_kmh, loop, start_m, start_lap))

    def pause(self) -> None:
        if self.route and self.route["state"] == "running":
            self.route["state"] = "paused"
            self._resume.clear()

    def resume(self) -> None:
        if self.route and self.route["state"] == "paused":
            self.route["state"] = "running"
            self._resume.set()

    async def stop(self) -> None:
        """停止一切並恢復真實定位。"""
        async with self._op:
            await self._cancel_route()
            self.route = None
            self.position = None
            try:
                await self.device.clear()
            except DeviceError as e:
                self.error = str(e)
                raise

    async def shutdown(self) -> None:
        async with self._op:
            if self._keepalive:
                self._keepalive.cancel()
            await self._cancel_route()
            await self.device.close()

    async def _keep_alive(self, every_s: float = 5.0) -> None:
        """停在定點時定期重送同一個座標，線被拔掉才能馬上發現並顯示在畫面上。"""
        while True:
            await asyncio.sleep(every_s)
            if self._op.locked():
                continue
            async with self._op:
                active = self.route and self.route["state"] == "running"
                if self.device.connected and self.position and not active:
                    try:
                        await self._send(self.position)
                    except DeviceError:
                        pass  # 訊息已寫進 self.error

    async def _send(self, point: Point) -> None:
        try:
            await self.device.set(*point)
        except DeviceError as e:
            self.error = str(e)
            self.position = None
            raise
        self.position = point
        self.error = None

    async def _run(self, points: list[Point], speed_kmh: float, loop: bool, start_m: float, start_lap: int) -> None:
        route = self.route
        if start_lap % 2:
            points = points[::-1]
        try:
            first_lap = True
            while True:
                offset = start_m if first_lap else 0.0
                for i, (point, travelled) in enumerate(walk(points, speed_kmh, self.tick_s, offset)):
                    if i == 0 and not first_lap:
                        continue  # 折返點上一圈已送過，不重送
                    await self._resume.wait()
                    await self._send(point)
                    route["travelled_m"] = travelled
                    await asyncio.sleep(self.tick_s)
                if not loop:
                    break
                route["laps"] += 1
                first_lap = False
                points = points[::-1]  # 循環＝原路折返，不會從終點瞬移回起點
            route["state"] = "finished"  # 走完後停在終點，定位維持在那裡
        except DeviceError:
            route["state"] = "error"
        except Exception as e:  # noqa: BLE001 — 不能讓路線無聲卡在「移動中」
            route["state"] = "error"
            self.error = f"路線中斷：{type(e).__name__}: {e}"

    async def _cancel_route(self) -> None:
        task, self._task = self._task, None
        self._resume.set()
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        if self.route and self.route["state"] in ("running", "paused"):
            self.route["state"] = "stopped"


class PointIn(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class RouteIn(BaseModel):
    points: list[PointIn] = Field(min_length=2, max_length=500)
    speed_kmh: float = Field(gt=0, le=200)
    loop: bool = False
    start_m: float = Field(default=0.0, ge=0)
    start_lap: int = Field(default=0, ge=0)


def create_app(device=None, tick_s: float = TICK_S) -> FastAPI:
    if device is None:
        device = FakeDevice() if os.getenv("GPS_SIM_FAKE") else Device()
    ctl = Controller(device, tick_s)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        yield
        await ctl.shutdown()  # 關掉程式時清除模擬定位

    app = FastAPI(title="gps-sim", lifespan=lifespan)
    app.state.controller = ctl

    async def guard(coro):
        try:
            await coro
        except DeviceError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return ctl.status()

    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/status")
    async def status():
        return ctl.status()

    @app.post("/api/connect")
    async def connect():
        return await guard(ctl.connect())

    @app.post("/api/teleport")
    async def teleport(p: PointIn):
        return await guard(ctl.teleport(validate_point((p.lat, p.lon))))

    @app.post("/api/route/start")
    async def route_start(r: RouteIn):
        points = [validate_point((p.lat, p.lon)) for p in r.points]
        return await guard(ctl.start_route(points, r.speed_kmh, r.loop, r.start_m, r.start_lap))

    @app.post("/api/route/pause")
    async def route_pause():
        ctl.pause()
        return ctl.status()

    @app.post("/api/route/resume")
    async def route_resume():
        ctl.resume()
        return ctl.status()

    @app.get("/api/search")
    async def search_place(q: str = ""):
        if len(q) > 200:
            raise HTTPException(status_code=422, detail="搜尋文字太長")
        try:
            return {"results": await geo.search(q)}
        except Exception as e:  # noqa: BLE001 — 外部服務失敗要講清楚
            raise HTTPException(status_code=502, detail=f"地點搜尋服務暫時無法使用：{type(e).__name__}") from e

    @app.get("/api/places")
    async def places_list():
        try:
            return await asyncio.to_thread(places.load)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"下載純點地圖失敗：{type(e).__name__}: {e}") from e

    @app.post("/api/places/refresh")
    async def places_refresh():
        try:
            return await asyncio.to_thread(places.refresh)
        except Exception as e:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=f"下載純點地圖失敗（保留舊資料）：{type(e).__name__}: {e}") from e

    @app.post("/api/stop")
    async def stop():
        return await guard(ctl.stop())

    return app


def main() -> None:
    import uvicorn

    port = int(os.getenv("GPS_SIM_PORT", "8765"))
    print(f"\n  gps-sim 已啟動 → http://127.0.0.1:{port}\n  結束請按 Ctrl+C（會自動恢復真實定位）\n")
    # loop="asyncio"：pymobiledevice3 的 userspace tunnel 以標準 asyncio 為準，不用 uvloop
    uvicorn.run(create_app(), host="127.0.0.1", port=port, loop="asyncio", log_level="warning")


if __name__ == "__main__":
    main()
