# gps-sim

在 Mac 上開一個網頁地圖，修改**自己 iPhone** 的定位：點地圖瞬移，或畫多點路線讓它照速度自動走。免越獄、免 sudo。

完整操作步驟與疑難排解見 [使用說明.md](使用說明.md)。

## 第一次使用（只做一次）

1. iPhone 用 **USB 線**接上這台 Mac，解鎖，跳出「信任這部電腦？」按**信任**。
2. iPhone 開啟開發者模式：**設定 → 隱私權與安全性 → 開發者模式 → 開啟**，手機會重開機，開機後再按一次「開啟」。
   - 找不到這個選項時，先在這個資料夾執行 `uv run pymobiledevice3 amfi reveal-developer-mode`，選項就會出現。

## 每次使用

```bash
cd ~/文件/personal/ai-playground/gps-sim
uv run python -m gps_sim.server
```

瀏覽器開 <http://127.0.0.1:8765>：

1. 按 **連線 iPhone**（第一次約 10–20 秒）。
2. **瞬移**：點地圖（或貼上 `緯度, 經度`）→ 按「瞬移到這裡」。
3. **路線**：切到「路線」→ 依序點出至少 2 個點 → 設速度 → 「開始移動」。可暫停、可勾選原路折返循環。
4. 結束時按 **停止並恢復真實定位**，或直接在終端機按 `Ctrl+C`。

## 一定要知道的三件事

- **線不能拔、程式不能關**：連線一斷，iOS 就會結束模擬，定位彈回真實位置。
- **封號風險**：定位遊戲的使用條款禁止改定位。這個工具沒有任何防偵測功能；瞬移到遠處後馬上互動最容易被標記。
- **停止後定位沒馬上回來**：開一下內建「地圖」App 重新定位，或開關一次定位服務。

## 連線失敗時

| 畫面訊息 | 處理 |
|---|---|
| 找不到 iPhone | 換條線、解鎖螢幕、重新按「信任」 |
| iPhone 沒有提供開發者服務 | 確認開發者模式已開；再執行 `uv run pymobiledevice3 mounter auto-mount` 後重連 |
| 連線中斷 | 重新按「連線 iPhone」，再瞬移或開始路線 |

## 不接手機先試介面

```bash
GPS_SIM_FAKE=1 uv run python -m gps_sim.server
```

## 開發

```bash
uv run pytest -q
```

- `gps_sim/route.py`：距離與路線內插（純數學）
- `gps_sim/device.py`：與 iPhone 的連線（pymobiledevice3，userspace tunnel ＋ DVT LocationSimulation）
- `gps_sim/server.py`：本機 API 與路線狀態機（只聽 127.0.0.1）
- `gps_sim/static/index.html`：地圖介面（Leaflet ＋ OpenStreetMap）
