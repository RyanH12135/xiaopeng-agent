#!/bin/bash
# 自动重试 git push（应对 GFW 间歇阻断：网络窗口与分类器窗口都短促）
# 用法: bash tools/retry_push.sh [次数] [间隔秒]
set -u
MAX=${1:-12}
SLEEP=${2:-6}
TOKEN=$(grep GITHUB_TOKEN .env | cut -d= -f2-)

for i in $(seq 1 "$MAX"); do
  echo "[try $i/$MAX] $(date +%H:%M:%S)"
  GIT_TERMINAL_PROMPT=0 git -c http.extraheader="AUTHORIZATION: Bearer $TOKEN" \
    -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=25 \
    push -u origin main 2>&1 | tail -3
  if git rev-parse --verify origin/main >/dev/null 2>&1; then
    echo "=== PUSH OK ==="
    exit 0
  fi
  sleep "$SLEEP"
done
echo "=== PUSH FAILED after $MAX tries ==="
exit 1
