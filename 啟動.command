#!/bin/zsh
# 在 Finder 裡按兩下這個檔案就能啟動 gps-sim，不用自己打指令。
cd "$(dirname "$0")" || exit 1
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

if ! command -v uv >/dev/null 2>&1; then
  echo ""
  echo "  找不到 uv。請先照 README 的「電腦的設定」安裝 uv，再回來按兩下這個檔案。"
  echo ""
  read -k 1 "?  按任意鍵關閉…"
  exit 1
fi

PORT="${GPS_SIM_PORT:-8765}"
if [[ -z "$GPS_SIM_NO_OPEN" ]]; then
  # 等伺服器起來後自動打開瀏覽器
  ( for i in {1..60}; do
      curl -s -o /dev/null "http://127.0.0.1:$PORT/api/status" && { open "http://127.0.0.1:$PORT"; break; }
      sleep 1
    done ) &
fi

echo ""
echo "  這個視窗要一直開著。用完之後，回到這個視窗按 Ctrl + C，或直接關掉視窗。"
# caffeinate：執行期間不讓 Mac 因為閒置而睡著（一睡著連線就斷）
caffeinate -i uv run python -m gps_sim.server
echo ""
read -k 1 "?  程式已結束，按任意鍵關閉…"
