"""與 iPhone 的連線：整個程式只維持一條 DVT 連線，重複送座標。

連線一斷，iOS 就會結束定位模擬，所以這條連線要活到使用者按「停止」為止。
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import AsyncExitStack
from typing import Optional

log = logging.getLogger("gps_sim.device")


class DeviceError(RuntimeError):
    """給使用者看的錯誤（訊息是中文、可直接顯示）。"""


class Device:
    """真實 iPhone（iOS 17+，免 sudo 的 userspace tunnel，走 USB）。"""

    def __init__(self) -> None:
        self._stack: Optional[AsyncExitStack] = None
        self._sim = None
        self._lock = asyncio.Lock()
        self.info: dict = {}

    @property
    def connected(self) -> bool:
        return self._sim is not None

    async def connect(self) -> dict:
        async with self._lock:
            if self.connected:
                return self.info
            # 延後 import：PyTCP 載入很慢，沒接手機時不必付這個成本
            from pymobiledevice3.exceptions import InvalidServiceError, NoDeviceConnectedError
            from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel
            from pymobiledevice3.services.dvt.instruments.dvt_provider import DvtProvider
            from pymobiledevice3.services.dvt.instruments.location_simulation import LocationSimulation

            stack = AsyncExitStack()
            try:
                rsd = await stack.enter_async_context(UserspaceRsdTunnel(serial=None))
                dvt = await stack.enter_async_context(DvtProvider(rsd))
                sim = await stack.enter_async_context(LocationSimulation(dvt))
            except NoDeviceConnectedError as e:
                await stack.aclose()
                raise DeviceError("找不到 iPhone：請用 USB 線接上、解鎖螢幕，並按「信任這部電腦」。") from e
            except InvalidServiceError as e:
                await stack.aclose()
                raise DeviceError(
                    "iPhone 沒有提供開發者服務：請確認已開啟「開發者模式」；"
                    "若已開啟，在終端機執行 `uv run pymobiledevice3 mounter auto-mount` 後再連線一次。"
                ) from e
            except Exception as e:  # noqa: BLE001 — 任何連線失敗都要回報給畫面
                await stack.aclose()
                log.exception("連線失敗")
                raise DeviceError(f"連線失敗：{type(e).__name__}: {e}") from e

            self._stack, self._sim = stack, sim
            self.info = {
                "name": getattr(rsd, "name", None) or getattr(rsd, "product_type", "iPhone"),
                "ios": getattr(rsd, "product_version", "?"),
                "udid": getattr(rsd, "udid", "?"),
            }
            return self.info

    async def set(self, lat: float, lon: float) -> None:
        async with self._lock:
            if not self.connected:
                raise DeviceError("尚未連線 iPhone")
            try:
                await self._sim.set(lat, lon)
            except Exception as e:  # noqa: BLE001
                log.exception("送出座標失敗")
                await self._drop()
                raise DeviceError(f"連線中斷，定位已恢復真實位置：{type(e).__name__}: {e}") from e

    async def clear(self) -> None:
        async with self._lock:
            if not self.connected:
                return
            try:
                await self._sim.clear()
            except Exception as e:  # noqa: BLE001
                await self._drop()
                raise DeviceError(f"清除定位失敗（連線已關閉，定位會自行恢復）：{e}") from e

    async def close(self) -> None:
        async with self._lock:
            if self.connected:
                try:
                    await self._sim.clear()
                except Exception:  # noqa: BLE001
                    pass
            await self._drop()

    async def _drop(self) -> None:
        stack, self._stack, self._sim, self.info = self._stack, None, None, {}
        if stack is not None:
            try:
                await stack.aclose()
            except Exception:  # noqa: BLE001
                log.debug("關閉連線時出錯", exc_info=True)


class FakeDevice:
    """不接手機的假裝置（GPS_SIM_FAKE=1），用來測試介面與路線邏輯。"""

    def __init__(self) -> None:
        self.connected = False
        self.info: dict = {}
        self.sent: list[tuple[float, float]] = []
        self.cleared = 0

    async def connect(self) -> dict:
        self.connected = True
        self.info = {"name": "假 iPhone（測試模式）", "ios": "-", "udid": "FAKE"}
        return self.info

    async def set(self, lat: float, lon: float) -> None:
        if not self.connected:
            raise DeviceError("尚未連線 iPhone")
        self.sent.append((lat, lon))

    async def clear(self) -> None:
        self.cleared += 1

    async def close(self) -> None:
        self.connected = False
        self.info = {}
