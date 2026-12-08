#!/usr/bin/env bash
# Step 8 端到端回归：verify（状态实测）→ 断言统计 → 只读校验 → dream-status 摘要
# 前置：先跑 ./rebuild.sh 生成 fixture
set -euo pipefail
cd "$(dirname "$0")"

AMK="../../scripts/amk.py"
V="vault"
O="out"

echo "════════ 0. 起真实监听端口 18777 ════════"
python -m http.server 18777 --bind 127.0.0.1 >/dev/null 2>&1 &
HTTP_PID=$!
cleanup() { kill "$HTTP_PID" 2>/dev/null || true; }
trap cleanup EXIT
python - <<'PY'
import socket, sys, time
for _ in range(60):
    s = socket.socket()
    s.settimeout(0.3)
    try:
        s.connect(("127.0.0.1", 18777))
        print("  ✔ 18777 已监听")
        sys.exit(0)
    except OSError:
        time.sleep(0.1)
    finally:
        s.close()
print("  ✘ 18777 起不来")
sys.exit(1)
PY

echo
echo "════════ 1. verify（实测，写 runtime-<date>.md）════════"
python "$AMK" verify --vault "$V" --out "$O"
REPORT=$(ls "$O"/runtime-*.md | tail -1)

echo
echo "════════ 2. 断言：四类声明各按预期落位 ════════"
python - "$REPORT" <<'PY'
import re, sys
from pathlib import Path
text = Path(sys.argv[1]).read_text(encoding="utf-8")

head = re.search(r"^- 结果: (.+)$", text, re.MULTILINE).group(1)
nums = {k: int(v) for k, v in re.findall(r"(通过|不一致|端口未监听|跳过) \*\*(\d+)\*\*", head)}
expect = {"通过": 4, "不一致": 4, "端口未监听": 1, "跳过": 1}
print(f"  实测统计：{nums}")
ok = True
for k, v in expect.items():
    hit = nums.get(k)
    flag = "✔" if hit == v else "✘"
    if hit != v:
        ok = False
    print(f"  {flag} {k}: 期望 {v} / 实际 {hit}")

# 逐条核对：每条断言都要落在正确的分区，防止「统计对但归类错」
parts = re.split(r"^## ", text, flags=re.MULTILINE)
sec = {}
for blk in parts[1:]:
    sec[blk.split("\n", 1)[0]] = blk

def in_sec(name, needle):
    for title, blk in sec.items():
        if name in title:
            return needle in blk
    return False

checks = [
    ("不一致", "gone/tool.txt"),
    ("不一致", "stale-tool"),
    ("不一致", "no-such-cmd-abc"),
    ("不一致", "log-level"),
    ("没有监听", "18778"),
    ("跳过", "/usr/local/bin/mihomo"),
    ("通过", "real/tool.txt"),
    ("通过", "18777"),
    ("通过", "allow-lan"),
    ("通过", "git"),          # 同路径两处引用（去重后仍 1 条，但要标出副本）
    ("不一致", "另有 1 处引用"),
    ("不一致", "第 6 行"),
]
for section, needle in checks:
    hit = in_sec(section, needle)
    if not hit:
        ok = False
    print(f"  {'✔' if hit else '✘'} [{section}] 含 {needle!r}")
if not ok:
    print("\n--- 报告全文 ---")
    print(text)
    sys.exit(1)
print("  ✔ 全部断言通过")
PY

echo
echo "════════ 3. 只读校验：verify 不得改 vault ════════"
CHANGED=$(git -C "$V" status --porcelain)
if [ -z "$CHANGED" ]; then
  echo "  ✔ git status 干净：verify 没有改动 vault 任何文件（因此也没刷新 verified）"
else
  echo "  ✘ vault 被改动："; echo "$CHANGED" | sed 's/^/    /'; exit 1
fi

echo
echo "════════ 4. 报告不进 manifest：apply 看不到它 ════════"
if [ -d "$O" ] && find "$O" -maxdepth 2 -name manifest.json | grep -q .; then
  echo "  ✘ 竟然生成了 manifest.json（verify 不该产提案）"; exit 1
fi
echo "  ✔ 只有 runtime-*.md，没有 manifest.json / proposal.md"

echo
echo "════════ 5. dream-status 顺带显示最新 runtime 摘要 ════════"
python "$AMK" dream-status --vault "$V" --out "$O" || true

echo
echo "✅ Step 8 跑完。报告：$REPORT"
