#!/usr/bin/env bash
# 重建 Step 16 fixture（幂等）：stats 的 freshness（verified 距今）分档
set -euo pipefail
cd "$(dirname "$0")"

rm -rf vault
mkdir -p vault/agent-memory/facts

python - <<'PY'
from datetime import date, timedelta
from pathlib import Path

V = Path("vault/agent-memory/facts")
t = date.today()
cases = {"fresh.md": t - timedelta(days=10), "over30.md": t - timedelta(days=60),
         "over90.md": t - timedelta(days=120), "over180.md": t - timedelta(days=200)}
for name, d in cases.items():
    (V / name).write_text(
        f"---\ntags:\n  - test\ndate: {d.isoformat()}\nverified: {d.isoformat()}\n---\n\n"
        f"# {name[:-3]}\n", encoding="utf-8")
(V / "missing.md").write_text("---\ntags:\n  - test\ndate: 2026-12-01\n---\n\n# missing\n",
                              encoding="utf-8")
PY

echo "step16 fixture 重建完成"
