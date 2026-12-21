#!/usr/bin/env bash
# Step 16 回归：stats --layout flat 输出 freshness（verified 距今）分档
set -euo pipefail
cd "$(dirname "$0")"

AMK="../../scripts/amk.py"
OUT=$(python "$AMK" stats --vault vault --layout flat)
echo "$OUT" | tail -3

python - "$OUT" <<'PY'
import sys
out = sys.argv[1]
fails = []
for k in ("共 5 篇", ">30 天 3", ">90 天 2", ">180 天 1", "缺 verified 1"):
    ok = k in out
    print(("  PASS  " if ok else "  FAIL  ") + f"输出含「{k}」")
    if not ok:
        fails.append(k)
sys.exit(1 if fails else 0)
PY

echo "✔ Step 16 全部通过"
