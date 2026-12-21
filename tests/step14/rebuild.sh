#!/usr/bin/env bash
# 重建 Step 14 fixture（幂等）：dream-conflicts（语义矛盾检测）离线回归
set -euo pipefail
cd "$(dirname "$0")"

rm -rf vault out
mkdir -p vault/agent-memory/facts

python - <<'PY'
from pathlib import Path

V = Path("vault/agent-memory/facts")


def w(name, verified, body):
    p = V / name
    p.write_text(f"---\ntags:\n  - test\ndate: 2026-12-08\nverified: {verified}\n---\n\n"
                 f"# {name[:-3]}\n\n{body}", encoding="utf-8")


# 1) 真冲突：同主语「默认数据库」、值不同
w("db-a.md", "2026-11-01", "- **默认数据库**：MySQL\n")
w("db-b.md", "2026-12-10", "- **默认数据库**：PostgreSQL\n")
# 2) 同义：措辞不同（表格格式也覆盖到）
w("deploy-a.md", "2026-12-01", "| 部署方式 | Docker Compose |\n")
w("deploy-b.md", "2026-12-02", "- **部署方式**：Docker Compose v2\n")
# 3) 同名不同实体（distinct）：两个不同服务都叫「服务端口」
w("port-a.md", "2026-12-01", "- **服务端口**：3001\n")
w("port-b.md", "2026-12-01", "- **服务端口**：7890\n")
# 4) 泛称主语「状态」→ 不进候选
w("st-a.md", "2026-12-01", "- **状态**：运行中\n")
w("st-b.md", "2026-12-01", "- **状态**：已停止\n")
# 5) 同一篇内部两行不同值 → 不配对（留给人工读）
w("same-file.md", "2026-12-01", "- **内部切换**：A\n- **内部切换**：B\n")
PY

echo "fixture 重建完成：$(find vault -name '*.md' | wc -l) 篇笔记"
