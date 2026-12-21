#!/usr/bin/env python3
"""Step 14 断言：dream-conflicts manifest（正例 / 同义 / distinct / 泛称过滤 / 同文件不配对）。"""
import json
import sys
from pathlib import Path

run = Path(sys.argv[1])
m = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
items = m["items"]
stats = m["stats"]
fails = []


def ck(cond, msg):
    print(("  PASS  " if cond else "  FAIL  ") + msg)
    if not cond:
        fails.append(msg)


confs = [i for i in items if i.get("action") == "conflict"]
ck(m.get("kind") == "conflicts" and m.get("version") == 2, "manifest 是 conflicts/v2")
ck(stats.get("conflict") == len(confs) and len(confs) >= 1, f"conflict 条数 {len(confs)}")
ck(all(i.get("state") == "frozen" and i.get("status") == "frozen" for i in confs),
   "conflict 条目状态是 frozen")
ck(all("proposed_edit" not in i and "create_file" not in i for i in confs),
   "conflict 不产 proposed_edit/create_file（dream-apply 不会动）")
db = [i for i in confs if i.get("subject") == "默认数据库"]
ck(len(db) == 1 and db[0]["pair"][0].endswith("db-a.md") and db[0]["pair"][1].endswith("db-b.md"),
   "默认数据库冲突对 = db-a vs db-b")
ck(bool(db) and db[0].get("newer") == "b", "newer = b（日期更晚的 PostgreSQL）")
ck(stats.get("same", 0) >= 1, f"same >= 1（{stats.get('same')}）")
ck(stats.get("distinct", 0) >= 1, f"distinct >= 1（{stats.get('distinct')}）")
ck(all(i.get("subject") != "状态" for i in items), "泛称主语「状态」不进候选")
ck(all("内部切换" not in i.get("subject", "") for i in items), "同一文件内两条不同值不配对")
ck(stats.get("error") == 0, "无 error")

print(f"\n结果：conflict {len(confs)} · same {stats.get('same')} · "
      f"distinct {stats.get('distinct')} · FAIL {len(fails)}")
sys.exit(1 if fails else 0)
