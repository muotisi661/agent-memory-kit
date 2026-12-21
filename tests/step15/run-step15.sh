#!/usr/bin/env bash
# Step 15 端到端回归：dream-apply 备份 + dream-restore 撤销
set -euo pipefail
cd "$(dirname "$0")"

AMK="../../scripts/amk.py"

echo "════════ 1. apply --yes（应生成 backup） ════════"
python "$AMK" dream-apply run_demo --yes | tail -3 | sed 's/^/  /'
[ -f run_demo/backup/backup_index.json ] && echo "  PASS  备份索引存在" || { echo "  FAIL  没有备份索引"; exit 1; }
python - <<'PY'
import json
from pathlib import Path
i = json.loads(Path("run_demo/backup/backup_index.json").read_text(encoding="utf-8"))
assert "notes/a.md" in i["files"] and i["files"]["notes/a.md"]["existed"] is True
assert "notes/newpage.md" in i["files"] and i["files"]["notes/newpage.md"]["existed"] is False
print("  PASS  backup_index 记了 existed true/false")
PY

echo "════════ 2. restore dry-run 不改文件 ════════"
BEFORE=$(sha256sum vault/notes/a.md | cut -d' ' -f1)
python "$AMK" dream-restore run_demo | sed 's/^/  /'
AFTER=$(sha256sum vault/notes/a.md | cut -d' ' -f1)
[ "$BEFORE" = "$AFTER" ] && echo "  PASS  dry-run 未改文件"
[ -f vault/notes/newpage.md ] && echo "  PASS  dry-run 未删新文件"

echo "════════ 3. restore --yes 还原 ════════"
python "$AMK" dream-restore run_demo --yes | sed 's/^/  /'
python - <<'PY'
from pathlib import Path
t = Path("vault/notes/a.md").read_text(encoding="utf-8")
assert t == "# 笔记\n\n这是一条 [[AI编程]] 断链示例。\n", repr(t)
assert not Path("vault/notes/newpage.md").exists()
print("  PASS  被覆盖文件已还原为原字节、新建文件已删除")
PY

echo "════════ 4. apply 后又改文件 → restore 拒绝，--force 才还原 ════════"
bash rebuild.sh >/dev/null
python "$AMK" dream-apply run_demo --yes >/dev/null
echo "外部改动" >> vault/notes/a.md
set +e
python "$AMK" dream-restore run_demo --yes > /tmp/step15.log 2>&1
CODE=$?
set -e
sed 's/^/  /' /tmp/step15.log
[ "$CODE" -ne 0 ] && echo "  PASS  冲突时拒绝还原（退出码 $CODE）" || { echo "  FAIL  应当拒绝"; exit 1; }
python "$AMK" dream-restore run_demo --yes --force >/dev/null
python - <<'PY'
from pathlib import Path
t = Path("vault/notes/a.md").read_text(encoding="utf-8")
assert t == "# 笔记\n\n这是一条 [[AI编程]] 断链示例。\n", repr(t)
print("  PASS  --force 还原回原字节")
PY

echo "════════ 5. --types 过滤：只应用 create ════════"
bash rebuild.sh >/dev/null
python "$AMK" dream-apply run_demo --yes --types create >/dev/null
python - <<'PY'
from pathlib import Path
a = Path("vault/notes/a.md").read_text(encoding="utf-8")
ok = Path("vault/notes/newpage.md").exists() and "[[AI编程]]" in a
print(("  PASS  " if ok else "  FAIL  ") + "--types create 只建了新页、edit 条目未动")
raise SystemExit(0 if ok else 1)
PY

echo "✔ Step 15 全部通过"
