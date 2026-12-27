#!/usr/bin/env bash
# Step 16 回归：stats --layout flat 按 volatility 分档 30/90/180 天统计超期 + lint 检查缺 volatility
set -euo pipefail
cd "$(dirname "$0")"

AMK="../../scripts/amk.py"
OUT=$(python "$AMK" stats --vault vault --layout flat)
echo "$OUT" | tail -3

python - "$OUT" <<'PY'
import sys
out = sys.argv[1]
fails = []
for k in ("共 7 篇", "超期 3", "state 1/3", "external 1/2", "stable 1/1",
          "缺 verified 1", "缺 volatility 1"):
    ok = k in out
    print(("  PASS  " if ok else "  FAIL  ") + f"输出含「{k}」")
    if not ok:
        fails.append(k)
sys.exit(1 if fails else 0)
PY

# lint 也要发现缺 volatility（flat 布局的 facts/procedures 必填）
LINT=$(python "$AMK" lint --vault vault --layout flat 2>&1 || true)
if echo "$LINT" | grep -q "缺 volatility"; then
    echo "  PASS  lint 报缺 volatility"
else
    echo "  FAIL  lint 没有报缺 volatility"
    exit 1
fi

echo "✔ Step 16 全部通过"
