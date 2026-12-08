#!/usr/bin/env bash
# Step 12 回归：auto-stub 页不能把断链目标「抬」过 min_hits（防左脚踩右脚）
set -euo pipefail
cd "$(dirname "$0")"
rm -rf vault && mkdir -p vault

python - <<'PY'
from pathlib import Path
V = Path("vault")
(V / "normal1.md").write_text("---\ntags: [note]\n---\n\n# n1\n\n正常页里解释 [[目标X]] 是做近似最近邻检索的一部分内容。\n", encoding="utf-8")
(V / "normal2.md").write_text("---\ntags: [note]\n---\n\n# n2\n\n另一篇正常页也把 [[目标X]] 当作检索结构讲了一遍。\n", encoding="utf-8")
(V / "normal3.md").write_text("---\ntags: [note]\n---\n\n# n3\n\n[[目标Z]] 第一次。\n", encoding="utf-8")
(V / "normal4.md").write_text("---\ntags: [note]\n---\n\n# n4\n\n[[目标Z]] 第二次。\n", encoding="utf-8")
(V / "normal5.md").write_text("---\ntags: [note]\n---\n\n# n5\n\n[[目标Z]] 第三次。\n", encoding="utf-8")
# 落点页：tags 含 auto-stub，正文把 目标X/目标Y 各引用 3 次（模拟摘录里出现链接的最坏情况）
(V / "stub-a.md").write_text(
    "---\ntags:\n  - concept\n  - auto-stub\n---\n\n# stub-a\n\n"
    "- 行一 [[目标X]]\n- 行二 [[目标X]]\n- 行三 [[目标X]]\n"
    "- 行四 [[目标Y]]\n- 行五 [[目标Y]]\n- 行六 [[目标Y]]\n", encoding="utf-8")
PY

python - <<'PY'
import importlib.util, sys
from pathlib import Path
spec = importlib.util.spec_from_file_location("amk", "../../scripts/amk.py")
amk = importlib.util.module_from_spec(spec); spec.loader.exec_module(amk)

vault = Path("vault")
notes = amk.sem_index(vault, set())
b1 = amk.sem_broken_links(notes, min_hits=1)
b3 = amk.sem_broken_links(notes, min_hits=3)

fails = []
def ck(c, m):
    print(("  PASS  " if c else "  FAIL  ") + m)
    if not c: fails.append(m)

ck(b1["目标X"]["count"] == 5, f"目标X 总引用 5（2 正常 + 3 stub），实际 {b1['目标X']['count']}")
ck(b1["目标X"]["normal"] == 2, f"目标X 正常页引用 2，实际 {b1['目标X']['normal']}")
ck("目标X" not in b3, "目标X 未过 min_hits=3（被 stub 抬不上去）")
ck("目标Y" not in b3, "目标Y（只有 stub 引用）未过门槛")
ck("目标Y" in b1 and b1["目标Y"]["normal"] == 0, "目标Y 仍被扫到（stub 里的断链不藏起来），normal=0")
ck("目标Z" in b3, "目标Z 3 个正常页引用 → 正常过门槛")

# 摘录不拿 stub 当素材
ms = amk.sem_collect_mentions(notes, "目标X")
ck(all(m["stem"] != "stub-a" for m in ms), "sem_collect_mentions 不摘 auto-stub 页")
ck(len(ms) == 2, f"目标X 摘到 2 条正常页原文，实际 {len(ms)}")

sys.exit(1 if fails else 0)
PY
echo "✔ Step 12 全部通过"
