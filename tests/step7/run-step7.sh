#!/usr/bin/env bash
# Step 7 端到端回归：dream → 审核 → apply → 验证
# 前置：先跑 ./rebuild.sh 生成 fixture
set -euo pipefail
cd "$(dirname "$0")"

AMK="../../scripts/amk.py"
V="vault"
O="out"

echo "════════ 1. dream（只读，产出提案）════════"
python "$AMK" dream --vault "$V" --out "$O" --state-db state.db --all
RUN=$(ls -d "$O"/*/ | tail -1)
RUN=${RUN%/}
echo
echo "run_dir = $RUN"

echo
echo "════════ 2. manifest 摘要 ════════"
python - "$RUN" <<'PY'
import json, sys, os
run = sys.argv[1]
m = json.load(open(os.path.join(run, "manifest.json"), encoding="utf-8"))
for it in m["items"]:
    print(f"{it['id']} {os.path.basename(it['target']):<26}{it['verdict']:<14}{it['confidence']:<12}"
          f"claim={(it.get('claim') or {}).get('value','-')}")
print()
print("汇总:", {k: v for k, v in m.get("counters", {}).items()})
PY

echo
echo "════════ 3. 只读校验：dream 不得改 vault ════════"
if [ -d "$V/.git" ]; then
  CHANGED=$(git -C "$V" status --porcelain)
  if [ -z "$CHANGED" ]; then
    echo "  ✔ git status 干净：dream 没有改动 vault 任何文件"
  else
    echo "  ✘ vault 被改动："; echo "$CHANGED" | sed 's/^/    /'; exit 1
  fi
else
  BEFORE=$(find "$V" -name '*.md' -exec sha256sum {} \; | sort)
  python "$AMK" dream --vault "$V" --out "$O/_dry2" --state-db state.db --all >/dev/null
  AFTER=$(find "$V" -name '*.md' -exec sha256sum {} \; | sort)
  if [ "$BEFORE" = "$AFTER" ]; then echo "  ✔ vault 内 md 文件 sha256 完全未变"; else echo "  ✘ vault 被修改"; exit 1; fi
fi

echo
echo "════════ 4. dream-status ════════"
python "$AMK" dream-status --vault "$V" --out "$O"

echo
echo "════════ 5. apply 前后 git diff（vault 若是 git 库）════════"
echo "（本 fixture 的 vault 不是 git 仓库，用 sha256 前后对比代替，见第 3 步）"

echo
echo "════════ 6. 路径穿越防护（提案里的 ../ 必须被拒）════════"
python - "$AMK" <<'PY'
import importlib.util, sys, tempfile
from pathlib import Path
spec = importlib.util.spec_from_file_location("amk", sys.argv[1])
amk = importlib.util.module_from_spec(spec); spec.loader.exec_module(amk)
with tempfile.TemporaryDirectory() as d:
    v = Path(d)
    (v / "facts").mkdir()
    ok = amk._inside_vault(v, "facts/a.md")
    print("  PASS  正常相对路径可解析 ->", ok.relative_to(v.resolve()).as_posix())
    bad_list = ["../evil.md", "facts/../../evil.md"]
    for bad in bad_list:
        try:
            amk._inside_vault(v, bad)
        except RuntimeError as e:
            print(f"  PASS  拒绝 {bad}（{e}）")
        else:
            print(f"  FAIL  {bad} 未被拒绝"); sys.exit(1)
PY

echo
echo "✅ Step 7 流程跑完。人工审核见 proposal.md；apply 用："
echo "   python $AMK dream-apply $RUN --yes"
