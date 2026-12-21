#!/usr/bin/env bash
# 重建 Step 9 fixture（幂等：每次从零生成 vault）
# 用途：dream-semantic（语义层 dreaming）端到端回归。
# 每个分支都有正例与反例：改名能配上的 / 配不上的 / 模型幻觉的 / 置信不足的 / 代码块里的。
set -euo pipefail
cd "$(dirname "$0")"

rm -rf vault out
mkdir -p vault/wiki/concepts vault/notes

python - <<'PY'
from pathlib import Path

V = Path("vault")
FM = "---\ntags:\n  - test\ndate: 2026-12-08\nverified: 2026-12-08\n---\n\n"

# ── 候选笔记（真实存在，供 [[Docker]] 与 [[AI编程]] 配对）
(V / "notes" / "Docker实践.md").write_text(FM + "# Docker 实践\n\n镜像、容器与网络。\n", encoding="utf-8")
(V / "wiki/concepts/AI 编程.md").write_text(FM + "# AI 编程\n\n用模型写代码的位置与边界。\n", encoding="utf-8")
(V / "notes" / "Codex.md").write_text(FM + "# Codex\n\n一个 CLI 编码代理的参考页。\n", encoding="utf-8")

# ── 主 fixture：五种断链分支各一条
(V / "wiki/concepts/沙箱.md").write_text(FM + """# 沙箱

容器隔离的第一层是 [[Docker]]，第二层是 [[虚拟化技术]]。
再往下讲，[[AI编程]] 这类工具在沙箱里跑要限制网络。

## 反例区

- 模型会幻觉 [[幻觉目标]]，应当被拦回 keep。
- 置信度不足的 [[低置信]] 不许改。
- 引用三次的通用概念 [[虚拟化技术]] 才够格新建。
- 生成内容过短的 [[短页概念]] 必须被校验拒掉。
- 再补两次，让它的引用数达到新建阈值：[[短页概念]] 与 [[短页概念]]。

## 中间重合反例

- [[Codex 对话汇总 2026-05]] 只与 Codex 局部重合，类型不同，不许改链。

```markdown
[[示例链接]] 出现在代码块里，是语法示例，不是断链。
```

## 第二处

前文提到的 [[Docker]] 与这里是同一处断链的两个引用位置。
虚拟化这一层再展开一次 [[虚拟化技术]]，凑满三次引用。
""", encoding="utf-8")

# ── wiki 索引：目录里够 5 篇才生成
for name, body in [
    ("沙箱", "沙箱是隔离机制。"),
    ("AI 编程", "AI 编程的边界。"),
    ("向量检索", "ANN 索引与量化。"),
    ("RAG", "检索增强生成的流程。"),
    ("Nginx", "反向代理与负载均衡。"),
]:
    p = V / "wiki/concepts" / f"{name}.md"
    if not p.exists():
        p.write_text(FM + f"# {name}\n\n{body}\n", encoding="utf-8")

# ── 脱敏探针：凭据形态字符串（非真凭据）出现在 brief 里，发模型前必须被 [REDACTED]
#    注：canary 在源码里分段拼接，避免本仓库自己的凭据闸门误报（string 运行时才成形）
(V / "wiki/concepts" / "脱敏探针.md").write_text(
    FM + "# 脱敏探针\n\n非真凭据的示例密钥：" + "sk-" + "CANARY1234567890ABCDEFGHIJ" + "。\n",
    encoding="utf-8")

# ── 干扰项：agent-memory 之外的普通笔记也要能扫到断链
(V / "notes" / "杂记.md").write_text(FM + "# 杂记\n\n随手提到 [[Docker]]。\n\n虚拟化技术 在另一篇笔记里也被提到一次。\n\nDocker 在这里被当成容器运行时与虚拟机做对比，不是链接，是正文陈述。\n", encoding="utf-8")

# ── 素材陷阱：[[素材陷阱]] 被引用 3 次，分散在 4 篇笔记里
#    · 相关页面导航列表项（引用 1，不该当素材）
#    · 元讨论行「不为消死链批量建空壳页…」（引用 2，不该当素材）
#    · 「> 关联：…」导航行（引用 3，老规则已拦）
#    · 「## 素材陷阱（详解）」节首句（唯一真素材，且不含概念名）
#    旧版收前两条 → 素材 2 处 → 建出零信息落点页（真库实测过）；
#    正确行为是只收节首句 1 条 → 素材不足 → keep。
#    必须拆成不同笔记：同一篇里收到第一条就 break，测不出第二条。
(V / "notes" / "陷阱笔记A.md").write_text(FM + """# 陷阱笔记A

## 🔗 相关页面

- [[素材陷阱]] - 把查询拆成多路并发调度的一层
""", encoding="utf-8")
(V / "notes" / "陷阱笔记B.md").write_text(FM + """# 陷阱笔记B

## 整理规范

- 不为消死链批量建空壳页：[[素材陷阱]] 这类概念标记是「待写」的自然状态，只修真死链。
""", encoding="utf-8")
(V / "notes" / "陷阱笔记C.md").write_text(FM + """# 陷阱笔记C

> 关联：[[素材陷阱]] | [[Docker]]

正文里也提一句，凑满第三次引用。
""", encoding="utf-8")
(V / "notes" / "陷阱笔记D.md").write_text(FM + """# 陷阱笔记D

## 素材陷阱（详解）

它是把一条查询拆给多个执行单元、再合并结果的一层调度机制，代价是多一次结果归并。
""", encoding="utf-8")
PY

echo "fixture 重建完成：$(find vault -name '*.md' | wc -l) 篇笔记"
