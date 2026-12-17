#!/usr/bin/env bash
# 开发用：起假平台 + 起本地 API + 无头截图，验证 UI 在真实数据下的样子
# 用法：bash tools/shot.sh
set -u
cd "$(dirname "$0")/.." || exit 1
EDGE="/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
mkdir -p /tmp/shots

cat > /tmp/mockcfg.json <<'EOF'
{
  "global": {"target": 0.92, "poll": 0.5, "report": 5.0, "concurrency": 10},
  "accounts": [
    {"base_url": "http://127.0.0.1:17802", "school_id": 0, "username": "demo", "password": "demo"}
  ]
}
EOF

./.venv/Scripts/python.exe tools/mock_platform.py --port 17802 --courses 6 --nodes 12 --duration 45 >/tmp/mock2.log 2>&1 &
MOCK=$!
sleep 1.5

./.venv/Scripts/python.exe -m app.main --no-window --port 7332 --no-single --config /tmp/mockcfg.json >/tmp/srv2.log 2>&1 &
SRV=$!
sleep 3

echo "control -> $(curl -s --max-time 5 -X POST -H 'Content-Type: application/json' \
  -d '{"action":"start","options":{"target":0.92,"report":5,"concurrency":10}}' \
  http://127.0.0.1:7332/api/control)"

sleep 7
"$EDGE" --headless=new --disable-gpu --hide-scrollbars --window-size=1360,880 \
  --virtual-time-budget=2500 --screenshot=/tmp/shots/run1.png "http://127.0.0.1:7332/" >/dev/null 2>&1
echo "shot1"

sleep 14
"$EDGE" --headless=new --disable-gpu --hide-scrollbars --window-size=1360,880 \
  --virtual-time-budget=2500 --screenshot=/tmp/shots/run2.png "http://127.0.0.1:7332/" >/dev/null 2>&1
echo "shot2"

sleep 20
"$EDGE" --headless=new --disable-gpu --hide-scrollbars --window-size=1360,880 \
  --virtual-time-budget=2500 --screenshot=/tmp/shots/run3.png "http://127.0.0.1:7332/" >/dev/null 2>&1
echo "shot3"

"$EDGE" --headless=new --disable-gpu --hide-scrollbars --window-size=1024,768 \
  --virtual-time-budget=2500 --screenshot=/tmp/shots/w1024.png "http://127.0.0.1:7332/" >/dev/null 2>&1
echo "shot-1024"

"$EDGE" --headless=new --disable-gpu --hide-scrollbars --window-size=1360,880 \
  --virtual-time-budget=3000 --screenshot=/tmp/shots/settings.png "http://127.0.0.1:7332/#settings" >/dev/null 2>&1
echo "shot-settings"

echo "state -> $(curl -s --max-time 5 'http://127.0.0.1:7332/api/state?since=0' | head -c 400)"
curl -s --max-time 5 -X POST -H 'Content-Type: application/json' -d '{"action":"stop"}' \
  http://127.0.0.1:7332/api/control >/dev/null

kill $SRV $MOCK 2>/dev/null
sleep 1
ls -la /tmp/shots/