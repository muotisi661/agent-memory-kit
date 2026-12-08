#!/usr/bin/env bash
# Step 10 回归：refresh-index —— 过期检测 / 现算写回 / 幂等 / 块外不动 / 无块跳过
set -euo pipefail
cd "$(dirname "$0")"
AMK="../../scripts/amk.py"
V="vault"
F="--files README.md,index.md,b/README.md"

echo "════════ 1. 检查：应报 2 个过期（README + b/README），index 无块被跳过 ════════"
set +e
OUT=$(python "$AMK" refresh-index --vault "$V" $F 2>&1)
CODE=$?
set -e
echo "$OUT" | sed 's/^/  /'
[ "$CODE" -eq 1 ] || { echo "  FAIL 过期时退出码应 1，实际 $CODE"; exit 1; }
echo "$OUT" | grep -q "^  ✘ 过期  README.md" || { echo "  FAIL 未报 README.md"; exit 1; }
echo "$OUT" | grep -q "^  ✘ 过期  b/README.md" || { echo "  FAIL 未报 b/README.md"; exit 1; }
echo "$OUT" | grep -q "无 AUTO 块（跳过，需先手工插入标记）：index.md" || { echo "  FAIL 未跳过 index.md"; exit 1; }
echo "  PASS  过期检测与跳过都正确"

cp "$V/README.md" readme.bak   # 用相对路径：Windows 下 Path("/tmp") 解析不到

echo "════════ 2. --write：写回并保住块外文字 ════════"
python "$AMK" refresh-index --vault "$V" $F --write | sed 's/^/  /'
python - <<'PY'
import re, sys
from pathlib import Path
t = Path("vault/README.md").read_text(encoding="utf-8")
old = Path("readme.bak").read_text(encoding="utf-8")
fails = []
def ck(c, m):
    print(("  PASS  " if c else "  FAIL  ") + m)
    if not c: fails.append(m)
ck("| `a/` | 2 |" in t, "统计块内 a/ 已从 1 纠正为 2")
ck("| `b/` | 2 |" in t, "统计块补上了 b/（z.md + README.md）")
ck("**合计（不含 archive）** | **6**" in t, "合计 = 根 2 + a 2 + b 2 = 6")
ck("> 手工写的导语，不能被脚本动。" in t, "块外导语未动")
ck("末尾手工文字。" in t, "块外结尾未动")
strip = lambda s: re.sub(r"<!-- AUTO:.*?:END -->", "", s, flags=re.S)
ck(strip(t) == strip(old), "非 AUTO 部分逐字未变")
b = Path("vault/b/README.md").read_text(encoding="utf-8")
ck("**2** 篇" in b, "COUNT 块算出 b/ 有 2 篇")
ck("手工尾巴。" in b, "COUNT 所在文件的块外文字未动")
sys.exit(1 if fails else 0)
PY

echo "════════ 3. 再检查：应 0 过期（幂等，含时间戳不触发误报） ════════"
python "$AMK" refresh-index --vault "$V" $F | sed 's/^/  /'
BEFORE=$(sha256sum "$V/README.md" | cut -d' ' -f1)
python "$AMK" refresh-index --vault "$V" $F --write >/dev/null
AFTER=$(sha256sum "$V/README.md" | cut -d' ' -f1)
[ "$BEFORE" = "$AFTER" ] && echo "  PASS  二次 --write 无改动（幂等）" || { echo "  FAIL 非幂等"; exit 1; }

echo "════════ 4. lint 应报 AUTO 过期（注入错数字后） ════════"
python - <<'PY'
from pathlib import Path
p = Path("vault/README.md")
p.write_text(p.read_text(encoding="utf-8").replace("**6**", "**999**", 1), encoding="utf-8")
PY
OUT2=$(python "$AMK" lint --vault "$V" --layout flat 2>&1 || true)
echo "$OUT2" | grep -E "AUTO 统计块与实测不符" | sed 's/^/  /'
echo "$OUT2" | grep -q "README.md: AUTO 统计块与实测不符" || { echo "  FAIL lint 未报"; exit 1; }
echo "  PASS  lint 能报 AUTO 过期"

python "$AMK" refresh-index --vault "$V" $F --write >/dev/null
python "$AMK" refresh-index --vault "$V" $F | sed 's/^/  /'
echo "✔ Step 10 全部通过"
