#!/usr/bin/env bash
# 重建 Step 7 fixture（幂等：每次从零生成 vault + state.db）
# 用途：dream 端到端回归。改 Phase 3 判定规则后重跑 run-step7.sh 即可验证没破坏已有机制。
set -euo pipefail
cd "$(dirname "$0")"

rm -rf vault state.db out
mkdir -p vault/agent-memory/facts

# ── fixture 1：contradicted / high（tool 输出与事实矛盾）
cat > vault/agent-memory/facts/test-contradicted.md <<'MD'
---
tags:
  - test
date: 2026-11-01
verified: 2026-11-01
---

# 测试：端口过时

`freellmapi` 的端口是 8080。

服务目录 `<PROJECT_DIR>/freellmapi/`，配置在 `config.yaml`，
上游仓库 https://github.com/muotisi661/freellmapi 。
MD

# ── fixture 2：stale（note 之后才出现的新值，来源是用户陈述）
cat > vault/agent-memory/facts/test-stale.md <<'MD'
---
tags:
  - test
date: 2026-11-01
verified: 2026-11-01
---

# 测试：版本陈旧

`qmd` 的版本是 v2.5.0。

装在 `<TOOLS_DIR>/qmd/`，索引库在 `<PROJECT_DIR>/qmd-index/`。
MD

# ── fixture 3：unverifiable / low(抄写)（唯一候选会话全文读过本文）
cat > vault/agent-memory/facts/test-copy.md <<'MD'
---
tags:
  - test
date: 2026-11-01
verified: 2026-11-01
---

# 测试：抄写型会话

`tallybook` 的端口是 8080。

服务目录 `<PROJECT_DIR>/tallybook/`，日志写到 `tallybook.log`。
MD

# ── fixture 4：循环证据（唯一"证据"是另一篇笔记的旧的副本）
cat > vault/agent-memory/facts/test-loop.md <<'MD'
---
tags:
  - test
date: 2026-11-01
verified: 2026-11-01
---

# 测试：笔记副本当证据

`ledgerd` 的端口是 7890。

服务目录 `<PROJECT_DIR>/ledgerd/`，日志写到 `run.log`。
MD

# ── 证据库（结构与真 state.db 对齐：tool_calls 只出现在 role='assistant' 行）
python - <<'PY'
import sqlite3, os, json
from datetime import datetime

db = "state.db"
if os.path.exists(db):
    os.remove(db)
con = sqlite3.connect(db)
cur = con.cursor()
cur.executescript("""
CREATE TABLE sessions(id TEXT PRIMARY KEY, title TEXT, started_at REAL, source TEXT);
CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT,
                      content TEXT, timestamp REAL, tool_calls TEXT, tool_name TEXT);
CREATE VIRTUAL TABLE messages_fts_trigram USING fts5(content, tokenize='trigram');
""")

_L = chr(10)

def ts(s):
    return datetime.strptime(s, "%Y-%m-%d %H:%M").timestamp()

msg_id = [0]
def add(sid, role, content, when, tool_calls=None, tool_name=None):
    msg_id[0] += 1
    cur.execute("INSERT INTO messages(id,session_id,role,content,timestamp,tool_calls,tool_name) VALUES(?,?,?,?,?,?,?)",
                (msg_id[0], sid, role, content, ts(when), tool_calls, tool_name))
    cur.execute("INSERT INTO messages_fts_trigram(rowid,content) VALUES(?,?)", (msg_id[0], content))

# ── 会话 1：真实运行时输出，端口 3001
cur.execute("INSERT INTO sessions VALUES(?,?,?,?)",
            ("fixture-contra", "freellmapi 启动日志", ts("2026-11-20 10:00"), "desktop"))
add("fixture-contra", "user", "启动一下 freellmapi 看看端口", "2026-11-20 09:59")
add("fixture-contra", "tool",
    json.dumps({"output": "freellmapi server started, listening on port 3001", "exit_code": 0}, ensure_ascii=False),
    "2026-11-20 10:00", tool_name="terminal")

# ── 会话 2：用户在 note 之后提到新版本（stale 的来源）
cur.execute("INSERT INTO sessions VALUES(?,?,?,?)",
            ("fixture-stale", "qmd 升级", ts("2026-11-25 15:00"), "desktop"))
add("fixture-stale", "user", "qmd version v2.5.3 installed successfully, 旧的是 v2.5.0", "2026-11-25 15:00")

# ── 会话 3：抄写型 —— assistant 用 read_file 读了 test-copy.md 全文，tool 行是文件内容展示
cur.execute("INSERT INTO sessions VALUES(?,?,?,?)",
            ("fixture-copy", "整理 test-copy 笔记", ts("2026-11-20 20:00"), "desktop"))
calls = [{"id": "call_copy01", "type": "function",
          "function": {"name": "read_file",
                       "arguments": json.dumps({"path": "<PROJECT_DIR>/dream-output/step7-fixture/vault/agent-memory/facts/test-copy.md"})}}]
add("fixture-copy", "assistant", "", "2026-11-20 20:00", tool_calls=json.dumps(calls), tool_name="read_file")
add("fixture-copy", "tool",
    _L.join(["1|---", "2|tags:", "3|  - test", "4|date: 2026-11-01", "5|verified: 2026-11-01", "6|---",
             "7|", "8|# 测试：抄写型会话", "9|",
             "10|`tallybook` 的端口是 8080。"]),
    "2026-11-20 20:01", tool_name="read_file")

# ── 会话 4：循环证据 —— read_file 展示的是另一篇笔记（旧值 8080），不是运行时输出
cur.execute("INSERT INTO sessions VALUES(?,?,?,?)",
            ("fixture-loop", "整理旧笔记", ts("2026-11-20 22:00"), "desktop"))
calls2 = [{"id": "call_loop01", "type": "function",
           "function": {"name": "read_file",
                        "arguments": json.dumps({"path": "<PROJECT_DIR>/dream-output/old-notes/代理端口备份.md"})}}]
add("fixture-loop", "assistant", "", "2026-11-20 22:00", tool_calls=json.dumps(calls2), tool_name="read_file")
add("fixture-loop", "tool",
    "1|# 代理端口备份" + _L + "2|" + _L + "3|`ledgerd` 的端口是 8080。" + _L + "4|" + _L + "5|旧笔记，2026-09 记录。",
    "2026-11-20 22:01", tool_name="read_file")

con.commit()
cur.execute("SELECT COUNT(*) FROM messages")
print(f"  state.db: 3 个会话 / {cur.fetchone()[0]} 条消息")
con.close()
PY

echo "✅ fixture 重建完成：vault/agent-memory/facts/*.md + state.db"

# ── vault 做成独立 git 仓库：apply 前后能跑真 git diff
git -C vault init -q
git -C vault add -A
git -C vault -c user.email=fixture@local -c user.name=fixture commit -q -m "fixture: 初始 3 篇 fact"
echo "   vault 已 git init + commit（apply 前后可 diff）"
