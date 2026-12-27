#!/usr/bin/env bash
# 重建 Step 16 fixture（幂等）：stats freshness 按 volatility 分档（S6 方案 v2）
set -euo pipefail
cd "$(dirname "$0")"

rm -rf vault
mkdir -p vault/agent-memory/facts

python - <<'PY'
from datetime import date, timedelta
from pathlib import Path

V = Path("vault/agent-memory/facts")
t = date.today()

def write(name, vol, days_ago=None):
    fm = ["---", "tags:", "  - test"]
    if vol:
        fm.append(f"volatility: {vol}")
    if days_ago is not None:
        d = (t - timedelta(days=days_ago)).isoformat()
        fm += [f"date: {d}", f"verified: {d}"]
    fm.append("---")
    (V / name).write_text("\n".join(fm) + f"\n\n# {name[:-3]}\n", encoding="utf-8")

# 正例：state 10 天未到期 / ext 60 天按 90 档未到期
write("fresh.md", "state", 10)
# 三档各一篇超期：state 60 / external 120 / stable 200
write("over30.md", "state", 60)
write("over90.md", "external", 120)
write("over180.md", "stable", 200)
# 分档生效的证据：60 天只对 state 算超期，external 档不算
write("ext60.md", "external", 60)
# 缺 verified（volatility 有）
write("missing.md", "state", None)
# 缺 volatility（按默认 state 30 天档算，并单独计数）
write("missing_vol.md", None, 10)
PY

echo "step16 fixture 重建完成"
