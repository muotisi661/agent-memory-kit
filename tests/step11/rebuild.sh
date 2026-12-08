#!/usr/bin/env bash
# 重建 Step 11 fixture（幂等）
set -euo pipefail
cd "$(dirname "$0")"
rm -rf vault
mkdir -p vault/wiki

python - <<'PY'
from pathlib import Path
V = Path("vault/wiki")

# a：有 frontmatter，没有任何 stamp 字段 → 追加三个键
(V / "a.md").write_text("---\ntags:\n  - concept\ndate: 2026-12-01\n---\n\n# a\n\n正文 a。\n",
                        encoding="utf-8")

# b：已有旧值（date/updated/updated_by/model 全旧）→ 替换而非重复
(V / "b.md").write_text("---\ntags: [concept]\nupdated: 2026-01-01\nupdated_by: agent\n"
                        "model: deepseek-flash\ndate: 2026-01-01\n---\n\n# b\n\n正文 b。\n",
                        encoding="utf-8")

# c：完全没有 frontmatter → 跳过（不擅自造一个，会把 H1 弄成 YAML）
(V / "c.md").write_text("# c\n\n没有 frontmatter 的笔记。\n", encoding="utf-8")

# d：已经是目标值 → unchanged
(V / "d.md").write_text("---\ntags: [concept]\nupdated: 2026-12-08\nupdated_by: dream-semantic\n"
                        "model: qwen-flash\n---\n\n# d\n\n正文 d。\n", encoding="utf-8")

# e：CRLF 行尾 → 写入后必须还是 CRLF（否则 git diff 会显示全文改动）
(V / "e.md").write_bytes(
    b"---\r\ntags: [concept]\r\ndate: 2026-12-02\r\n---\r\n\r\n# e\r\n\r\nCRLF \xe6\xad\xa3\xe6\x96\x87\xe3\x80\x82\r\n")

# f：model 是空值（库里有 3 篇这种坏数据）→ 应被填上
(V / "f.md").write_text("---\ntags: [concept]\nmodel:\n---\n\n# f\n\n正文 f。\n", encoding="utf-8")
PY
echo "fixture 重建完成"
