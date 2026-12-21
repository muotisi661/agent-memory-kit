#!/usr/bin/env bash
# 重建 Step 15 fixture（幂等）：dream-apply 备份 + dream-restore
set -euo pipefail
cd "$(dirname "$0")"

rm -rf vault run_demo
mkdir -p vault/notes run_demo

python - <<'PY'
import hashlib, json
from pathlib import Path

v = Path("vault")
orig = "# 笔记\n\n这是一条 [[AI编程]] 断链示例。\n"
(v / "notes" / "a.md").write_bytes(orig.encode("utf-8"))   # 按字节写，避免 Windows 换行翻译
sha = hashlib.sha256((v / "notes" / "a.md").read_bytes()).hexdigest()
m = {
    "version": 2, "kind": "semantic", "run_id": "test15",
    "generated_at": "2026-12-21T00:00:00", "vault": str(v.resolve()), "model": "fake",
    "items": [
        {"id": "p001", "task": "gap", "action": "edit", "target": "notes/a.md",
         "sha": sha, "line": 3,
         "proposed_edit": {"old": "[[AI编程]]", "new": "[[AI 编程]]"},
         "confidence": "high", "reason": "test", "status": "pending", "applied_at": None},
        {"id": "p002", "task": "wiki", "action": "create",
         "create_file": {"path": "notes/newpage.md", "content": "# new\n", "overwrite": False},
         "confidence": "high", "reason": "test", "status": "pending", "applied_at": None},
    ],
}
(Path("run_demo") / "manifest.json").write_text(
    json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
PY

echo "step15 fixture 重建完成"
