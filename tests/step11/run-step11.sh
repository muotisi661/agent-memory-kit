#!/usr/bin/env bash
# Step 11 回归：stamp —— 追加 / 替换 / 幂等 / 跳过无 frontmatter / 保留 CRLF / 空 model 修复
set -euo pipefail
cd "$(dirname "$0")"
AMK="../../scripts/amk.py"
V="vault"

echo "════════ 1. dry-run 不落盘 ════════"
BEFORE=$(python - <<'PY'
import hashlib, pathlib
print(hashlib.sha256(b"".join(p.read_bytes() for p in sorted(pathlib.Path("vault/wiki").glob("*.md")))).hexdigest())
PY
)
python "$AMK" stamp --vault "$V" --files wiki --by dream-semantic --model qwen-flash --dry-run | sed 's/^/  /'
AFTER=$(python - <<'PY'
import hashlib, pathlib
print(hashlib.sha256(b"".join(p.read_bytes() for p in sorted(pathlib.Path("vault/wiki").glob("*.md")))).hexdigest())
PY
)
[ "$BEFORE" = "$AFTER" ] && echo "  PASS  dry-run 无改动" || { echo "  FAIL dry-run 改了文件"; exit 1; }

echo "════════ 2. 真写入：6 个文件的分类结果 ════════"
python "$AMK" stamp --vault "$V" --files wiki --by dream-semantic --model qwen-flash | sed 's/^/  /'

python - <<'PY'
import re, sys
from datetime import date
from pathlib import Path
TODAY = date.today().isoformat()   # stamp 写当天日期；写死日期会让测试隔天必红
W = Path("vault/wiki")
fails = []
def ck(c, m):
    print(("  PASS  " if c else "  FAIL  ") + m)
    if not c: fails.append(m)

a = (W / "a.md").read_text(encoding="utf-8")
ck(f"updated: {TODAY}" in a and "updated_by: dream-semantic" in a and "model: qwen-flash" in a,
   "a：三个字段都追加了")
ck(a.index("tags:") < a.index("date:") < a.index("updated:"), "a：原字段顺序保留，新键追加在末尾")

b = (W / "b.md").read_text(encoding="utf-8")
ck(b.count("updated:") == 1, f"b：updated 只有一行（实际 {b.count('updated:')}）")
ck(f"updated: {TODAY}" in b and "updated: 2026-01-01" not in b, "b：旧 updated 被替换")
ck("updated_by: agent" not in b, "b：旧 updated_by 被替换")
ck("model: deepseek-flash" not in b and "model: qwen-flash" in b, "b：旧 model 被替换")

c = (W / "c.md").read_text(encoding="utf-8")
ck(c.startswith("# c\n"), "c：无 frontmatter 未被改造（仍以 H1 开头）")

d = (W / "d.md").read_text(encoding="utf-8")
ck(d.count("updated_by:") == 1, "d：已一致，没有被重复追加")

raw_e = (W / "e.md").read_bytes()
ck(b"\r\n" in raw_e and raw_e.count(b"\r\n") >= 6, "e：CRLF 行尾保留")
ck("updated_by: dream-semantic".encode() in raw_e, "e：字段确实写进去了")
ck(b"---\r\n" in raw_e, "e：frontmatter 定界符仍是 CRLF")

f = (W / "f.md").read_text(encoding="utf-8")
ck("model: qwen-flash" in f, "f：空 model 值被填上（库里 3 篇这种坏数据）")
ck("model:\n" not in f, "f：不再留空 model 行")
sys.exit(1 if fails else 0)
PY

echo "════════ 3. 幂等：再跑一次应全部 unchanged ════════"
OUT=$(python "$AMK" stamp --vault "$V" --files wiki --by dream-semantic --model qwen-flash)
echo "$OUT" | tail -1 | sed 's/^/  /'
echo "$OUT" | grep -q "盖章 0 · 未变 5 · 无 frontmatter 1" || { echo "  FAIL 统计不符"; exit 1; }
echo "  PASS  二次执行零改动"

echo "════════ 4. 不传 --model 时不动 model 字段 ════════"
python "$AMK" stamp --vault "$V" --files wiki/b.md --by agent --date 2027-01-01 | sed 's/^/  /'
python - <<'PY'
import sys
from pathlib import Path
t = Path("vault/wiki/b.md").read_text(encoding="utf-8")
ok = ("model: qwen-flash" in t) and ("updated_by: agent" in t) and ("updated: 2027-01-01" in t)
print(("  PASS  " if ok else "  FAIL  ") + "只改 updated/updated_by，model 保持 qwen-flash 不变")
sys.exit(0 if ok else 1)
PY

echo "════════ 5. --files 支持逗号分隔多路径 ════════"
python "$AMK" stamp --vault "$V" --files wiki/a.md,wiki/d.md --by cron --date 2027-02-02 | tail -1 | sed 's/^/  /'
echo "  PASS  多路径可解析"

echo "✔ Step 11 全部通过"
