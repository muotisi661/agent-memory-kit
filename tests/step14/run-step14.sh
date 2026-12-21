#!/usr/bin/env bash
# Step 14 端到端回归：dream-conflicts（假网关，离线可重复）
set -euo pipefail
cd "$(dirname "$0")"

AMK="../../scripts/amk.py"
PORT=18098
export FREELMAPI_KEY=test-key

python fake_gateway.py "$PORT" >/dev/null 2>&1 &
GW=$!
cleanup() { kill "$GW" 2>/dev/null || true; }
trap cleanup EXIT
python - "$PORT" <<'PY'
import socket, sys, time
port = int(sys.argv[1])
for _ in range(100):
    s = socket.socket(); s.settimeout(0.2)
    if s.connect_ex(("127.0.0.1", port)) == 0:
        s.close(); break
    s.close(); time.sleep(0.05)
else:
    sys.exit("fake gateway 没起来")
PY

echo "════════ 1. dry-run 不落盘 ════════"
python "$AMK" dream-conflicts --vault vault --out out_dry \
  --api-base "http://127.0.0.1:$PORT" --model fake --dry-run >/dev/null
[ ! -d out_dry ] && echo "  PASS  dry-run 未创建输出目录"

echo "════════ 2. 正式跑 ════════"
python "$AMK" dream-conflicts --vault vault --out out \
  --api-base "http://127.0.0.1:$PORT" --model fake | sed 's/^/  /'
RUN=$(ls -d out/*/ | head -1)
python assert_step14.py "$RUN"

echo "✔ Step 14 全部通过"
