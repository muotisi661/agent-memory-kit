#!/usr/bin/env bash
# 重建 Step 10 fixture（幂等）
# 用途：refresh-index（AUTO 统计块现算）回归。
set -euo pipefail
cd "$(dirname "$0")"
rm -rf vault
mkdir -p vault/a vault/b

python - <<'PY'
from pathlib import Path
V = Path("vault")
(V / "a").mkdir(parents=True, exist_ok=True)
(V / "b").mkdir(parents=True, exist_ok=True)
for n in ("x", "y"):
    (V / "a" / f"{n}.md").write_text(f"---\ntags:\n  - test\n---\n\n# {n}\n", encoding="utf-8")
(V / "b" / "z.md").write_text("---\ntags:\n  - test\n---\n\n# z\n", encoding="utf-8")

# 根 README：块内是错数字，块外有人工文字（必须保住）
(V / "README.md").write_text("""# 说明

> 手工写的导语，不能被脚本动。

<!-- AUTO:STATS:BEGIN -->
| 目录 | 篇数 |
|---|---|
| `a/` | 1 |
<!-- AUTO:STATS:END -->

末尾手工文字。
""", encoding="utf-8")

# index.md：完全没有块 → 应被跳过
(V / "index.md").write_text("# 索引\n\n没有 AUTO 块。\n", encoding="utf-8")

# 子目录 README：COUNT 块
(V / "b" / "README.md").write_text("""# b 目录

- **当前数量**：<!-- AUTO:COUNT:BEGIN dir=b -->0 篇<!-- AUTO:COUNT:END -->

手工尾巴。
""", encoding="utf-8")
PY
echo "fixture 重建完成"
