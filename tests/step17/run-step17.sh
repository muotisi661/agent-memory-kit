#!/usr/bin/env bash
# Step 17 回归：amk.py gc —— 按文件名日期回收过期流水（dry-run / 只 move 不删 / 无日期不动 / 复跑 0）
set -euo pipefail
cd "$(dirname "$0")"

AMK="../../scripts/amk.py"
WORK="work"
rm -rf "$WORK"
mkdir -p "$WORK/vault/reports"

# fixture 日期一律相对今天现算，不写死（AGENTS.md 硬规则 2）
python - "$WORK/vault" <<'PY'
import sys, datetime
from pathlib import Path
v = Path(sys.argv[1]) / "reports"
today = datetime.date.today()
def mk(name, days_ago):
    d = today - datetime.timedelta(days=days_ago)
    (v / f"整理报告_{d.isoformat()}-{name}.md").write_text("---\ntags: [report]\n---\n\n# t\n", encoding="utf-8")
mk("old", 45)      # 过期
mk("old2", 31)     # 过期（刚好超 30）
mk("fresh", 10)    # 未过期
(v / "无日期笔记.md").write_text("---\ntags: [report]\n---\n\n# t\n", encoding="utf-8")
(v / "README.md").write_text("---\ntags: [report]\n---\n", encoding="utf-8")
PY

fails=0
check() { # check <描述> <条件结果 0/1>
  if [ "$2" -eq 0 ]; then echo "  PASS  $1"; else echo "  FAIL  $1"; fails=$((fails+1)); fi
}

# 1) dry-run：列出 2 篇过期，退出码 1，不动文件
set +e; OUT=$(python "$AMK" gc --vault "$WORK/vault" 2>&1); RC=$?; set -e
echo "$OUT" | head -5
echo "$OUT" | grep -q "过期 2（> 30 天）"; check "dry-run 报过期 2 篇" $?
[ "$RC" -eq 1 ]; check "dry-run 有过期项退出码 1（实测 $RC）" $?
[ ! -d "$WORK/vault/archive" ]; check "dry-run 未建 archive/（没动文件）" $?

# 2) --apply：移走 2 篇到 archive/reports/，退出码 0，只 move 不删
python "$AMK" gc --vault "$WORK/vault" --apply >/dev/null
[ $(ls "$WORK/vault/reports"/整理报告_*.md | wc -l) -eq 1 ]; check "reports/ 只剩 1 篇未过期" $?
[ $(ls "$WORK/vault/archive/reports"/*.md | wc -l) -eq 2 ]; check "archive/reports/ 收到 2 篇" $?
[ -f "$WORK/vault/reports/无日期笔记.md" ]; check "无日期文件原地不动" $?
[ -f "$WORK/vault/reports/README.md" ]; check "README.md 不动" $?
TOTAL=$(( $(find "$WORK/vault" -name '*.md' | wc -l) ))
[ "$TOTAL" -eq 5 ]; check "全库 md 数不变（5 篇，无删除）" $?

# 3) 复跑：「过期 0」且退出码 0（幂等）
set +e; OUT2=$(python "$AMK" gc --vault "$WORK/vault" 2>&1); RC2=$?; set -e
echo "$OUT2" | head -1
echo "$OUT2" | grep -q "过期 0（> 30 天）"; check "复跑报过期 0" $?
[ "$RC2" -eq 0 ]; check "复跑退出码 0（实测 $RC2）" $?

# 4) 同名冲突：archive 已有同名但内容不同 → 不覆盖，加后缀另存
python - "$WORK/vault" <<'PY'
import sys, datetime
from pathlib import Path
v = Path(sys.argv[1])
d = (datetime.date.today() - datetime.timedelta(days=60)).isoformat()
src = v / "reports" / f"整理报告_{d}-dup.md"
src.write_text("---\ntags: [report]\n---\n\n新内容\n", encoding="utf-8")
dst = v / "archive" / "reports" / src.name
dst.write_text("---\ntags: [report]\n---\n\n旧内容\n", encoding="utf-8")
PY
python "$AMK" gc --vault "$WORK/vault" --apply >/dev/null
grep -q "旧内容" "$WORK/vault/archive/reports"/*-dup.md; check "同名不同内容：已有归档未被覆盖" $?
ls "$WORK/vault/archive/reports"/*-dup-*.md >/dev/null 2>&1; check "同名不同内容：新文件加时间后缀另存" $?
if ls "$WORK/vault/reports"/*-dup.md >/dev/null 2>&1; then NOT_MOVED=1; else NOT_MOVED=0; fi
check "同名冲突后 reports/ 源文件已移走（move 而不是删）" $NOT_MOVED

rm -rf "$WORK"
[ "$fails" -eq 0 ] && echo "✔ Step 17 全部通过" || { echo "✘ Step 17 失败 $fails 项"; exit 1; }
