#!/usr/bin/env bash
# Step 9 端到端回归：dream-semantic（假网关，离线可重复）
#   1. dry-run 不落盘
#   2. gap + wiki 全流程 → manifest 断言（正例/反例/防幻觉/防代码块）
#   3. apply dry-run 不落盘
#   4. apply --yes 真正写入，逐处校验
#   5. 拿旧 manifest 再 apply → 必须整体拒绝
set -euo pipefail
cd "$(dirname "$0")"

AMK="../../scripts/amk.py"
PORT=18099
export FREELMAPI_KEY=test-key
rm -f fake_gateway_requests.jsonl

python fake_gateway.py "$PORT" >/dev/null 2>&1 &
GW=$!
cleanup() { kill "$GW" 2>/dev/null || true; }
trap cleanup EXIT
python - "$PORT" <<'PY'
import socket, sys, time
port = int(sys.argv[1])
for _ in range(100):
    s = socket.socket(); s.settimeout(0.2)
    if s.connect_ex(("127.0.0.1", port)) == 0:
        s.close(); break
    s.close(); time.sleep(0.05)
else:
    sys.exit("fake gateway 没起来")
PY

echo "════════ 1. dry-run 不落盘 ════════"
python "$AMK" dream-semantic --vault vault --out out_dry --task both --allow-create \
  --api-base "http://127.0.0.1:$PORT" --model fake --dry-run >/dev/null
[ ! -d out_dry ] && echo "  PASS  dry-run 未创建输出目录"

echo "════════ 2. 正式跑（gap + wiki） ════════"
python "$AMK" dream-semantic --vault vault --out out --task both --allow-create \
  --api-base "http://127.0.0.1:$PORT" --model fake | sed 's/^/  /'
RUN=$(ls -d out/*/ | head -1)
python assert_step9.py "$RUN" vault

echo "════════ 2b. --llm-page 路径：短内容必须被拒 ════════"
python "$AMK" dream-semantic --vault vault --out out_llm --task gap --allow-create \
  --min-create-hits 3 --api-base "http://127.0.0.1:$PORT" --model fake --llm-page >/dev/null
python - <<'PY'
import json, glob, sys
m = json.load(open(sorted(glob.glob("out_llm/*/manifest.json"))[-1], encoding="utf-8"))
it = [i for i in m["items"] if i.get("link_target") == "短页概念"]
ok = it and it[0]["action"] == "keep" and "内容过短" in it[0]["reason"]
print(("  PASS  " if ok else "  FAIL  ") + "--llm-page 生成的短页被校验拒绝并 keep")
sys.exit(0 if ok else 1)
PY

echo "════════ 2c. 脱敏：凭据形态不进模型 prompt ════════"
python - <<'PY'
import sys, pathlib
p = pathlib.Path("fake_gateway_requests.jsonl")
raw = p.read_text(encoding="utf-8") if p.exists() else ""
ok = bool(raw) and "sk-CANARY" not in raw and "[REDACTED]" in raw
print(("  PASS  " if ok else "  FAIL  ") + "凭据形态字符串在发模型前被脱敏为 [REDACTED]")
sys.exit(0 if ok else 1)
PY

echo "════════ 3. apply dry-run ════════"
BEFORE=$(sha256sum vault/wiki/concepts/沙箱.md | cut -d' ' -f1)
python "$AMK" dream-apply "$RUN" | sed 's/^/  /'
AFTER=$(sha256sum vault/wiki/concepts/沙箱.md | cut -d' ' -f1)
[ "$BEFORE" = "$AFTER" ] && echo "  PASS  dry-run 未改动源文件"
[ ! -f vault/wiki/concepts/虚拟化技术.md ] && echo "  PASS  dry-run 未创建新文件"

echo "════════ 4. apply --yes ════════"
cp "$RUN/manifest.json" /tmp/step9-manifest.json
python "$AMK" dream-apply "$RUN" --yes | sed 's/^/  /'

python - <<'PY'
import json, sys
from pathlib import Path
vault = Path("vault")
text = (vault / "wiki/concepts/沙箱.md").read_text(encoding="utf-8")
fails = []
def ck(c, m):
    print(("  PASS  " if c else "  FAIL  ") + m)
    if not c: fails.append(m)
ck("[[Docker]]" in text, "[[Docker]] 保持原样（不同名不改链）")
ck("[[Docker实践]]" not in text, "没有硬改成 Docker实践")
ck("[[AI 编程]]" in text, "[[AI编程]] 已改写为 [[AI 编程]]")
ck("[[示例链接]]" in text, "代码块里的示例链接保持原样")
page = vault / "wiki/concepts/虚拟化技术.md"
pt = page.read_text(encoding="utf-8") if page.exists() else ""
ck(page.exists() and "## 库内出现" in pt and pt.count("- [[") >= 2,
   "新建页存在且是提取式（≥2 条库内原文摘录）")
idx = vault / "wiki/concepts/_index.md"
ck(idx.exists(), "索引页已落盘")
if idx.exists():
    it = idx.read_text(encoding="utf-8")
    ck("[[沙箱]]" in it and "幻觉页" not in it, "索引含真实页、不含幻觉页")
m = json.loads(Path("out").glob("*/manifest.json").__next__().read_text(encoding="utf-8"))
ck(all(i["status"] != "pending" for i in m["items"] if i["action"] != "keep"),
   "已应用条目不再 pending")
sys.exit(1 if fails else 0)
PY

echo "════════ 5. 旧 manifest 再 apply → 必须整体拒绝 ════════"
mkdir -p out2/rerun
cp /tmp/step9-manifest.json out2/rerun/manifest.json
set +e
python "$AMK" dream-apply out2/rerun --yes > /tmp/step9-reapply.log 2>&1
CODE=$?
set -e
sed 's/^/  /' /tmp/step9-reapply.log
if [ "$CODE" -ne 0 ]; then echo "  PASS  二次 apply 退出码 $CODE（拒绝）"; else
  echo "  FAIL  二次 apply 居然成功了"; exit 1; fi

echo "✔ Step 9 全部通过"
