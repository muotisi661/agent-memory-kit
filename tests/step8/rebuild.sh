#!/usr/bin/env bash
# 重建 Step 8 fixture（幂等：每次从零生成 vault + 探针目标）
# 用途：verify（C 方案状态实测）端到端回归。
# 四类声明各有「应通过」和「应不一致」各一条，避免只测happy path。
set -euo pipefail
cd "$(dirname "$0")"

rm -rf vault out
mkdir -p vault/agent-memory/facts

python - <<'PY'
import os
from pathlib import Path

base = Path(os.getcwd())
B = base.as_posix()                       # <PROJECT_DIR>/agent-memory-kit/tests/step8

# ── 探针目标（真实存在的路径 / 配置文件）
(base / "real").mkdir(parents=True, exist_ok=True)
(base / "real" / "tool.txt").write_text("ok\n", encoding="utf-8")
(base / "stale-tool").mkdir(exist_ok=True)
(base / "cfg").mkdir(exist_ok=True)
(base / "cfg" / "app.yaml").write_text("allow-lan: false\nlog-level: info\n", encoding="utf-8")

facts = base / "vault" / "agent-memory" / "facts"
FM = "---\ntags:\n  - test\ndate: 2026-12-08\nverified: 2026-12-08\n---\n\n"

# ── C1 路径：存在 / 不存在 / 声称已删除但还在 / 跨平台 / 示例行
(facts / "test-path.md").write_text(FM + f"""# 测试：路径存在性

- 主工具装在 `{B}/real/tool.txt`，是入口。
- 旧工具在 `{B}/gone/tool.txt`，还没删。
- 备用入口也指向 `{B}/gone/tool.txt`（同一路径的第二处引用，测去重漏报）。
- 缓存目录 `{B}/stale-tool` 已被删除。
- 云主机上的 mihomo 在 `/usr/local/bin/mihomo`。
- 示例路径 `D:\\example\\demo` 不参与探测。
""", encoding="utf-8")

# ── C2 命令：存在 / 不存在
(facts / "test-cmd.md").write_text(FM + """# 测试：命令可用性

- `git` 命令可用。
- `no-such-cmd-abc` 命令可用。
""", encoding="utf-8")

# ── C3 端口：监听中（run-step8.sh 会起 18777）/ 未监听
(facts / "test-port.md").write_text(FM + """# 测试：端口实况

`demo-http` 端口 18777 正在监听。
`fake-svc` 端口 18778 正在监听。
""", encoding="utf-8")

# ── C4 配置值：一致 / 不一致
(facts / "test-config.md").write_text(FM + f"""# 测试：配置值

配置文件 `{B}/cfg/app.yaml` 里 `allow-lan` 为 false。
配置文件 `{B}/cfg/app.yaml` 里 `log-level` 为 debug。
""", encoding="utf-8")

print(f"  探针目标：{B}/real/tool.txt · {B}/stale-tool · {B}/cfg/app.yaml")
PY

# 跨平台 fixture 用的 POSIX 路径在 Windows 上不存在是正常的（就是要它 skipped）
echo "✅ fixture 重建完成：vault/agent-memory/facts/*.md（4 篇 / 10 条声明）"

# vault 做成独立 git 仓库：verify 前后可 diff（证明它不写 vault）
git -C vault init -q
git -C vault add -A
git -C vault -c user.email=fixture@local -c user.name=fixture commit -q -m "fixture: step8 初始 4 篇 fact"
echo "   vault 已 git init + commit"
