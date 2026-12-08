---
tags:
  - system
  - reference
---

# 记忆库索引

## 结构

```
kernel/            L0 内核记忆（每次注入，≤2200 字符）
memory/
├── user-profiles/   完整用户画像
├── facts/           事实、配置、踩坑
├── procedures/      可复用流程
├── session-notes/   会话摘要
└── context-snapshots/ 项目状态
archive/           L3 原始归档
```

## 规则速查

| 场景 | 动作 |
|---|---|
| 跨会话必需 + 写错有损失 + 一行能写完 | 进 kernel/ |
| 其余有价值的 | 写 memory/ 对应目录，kernel 留一行指针 |
| 端口/密码/版本号 | 只记「去哪查 + 怎么验」 |
| 任务进度/一次性状态 | 不写，靠会话归档 |

详见 docs/02-write-protocol.md 与 docs/03-promotion-demotion.md。

## 统计

> 示例：这一块的数字由 `amk.py refresh-index --write` 现算，**不要手写**。
> 手写的「最后更新: 2026-10-28」这种写法一旦忘记改就会骗人；frontmatter 的
> `updated` / `updated_by` / `model` 由 `amk.py stamp` 维护。

<!-- AUTO:STATS:BEGIN -->
_统计时间：2026-12-08 09:34 · 口径：按目录数 `*.md`，不含 `archive/` 与点目录_

| 目录 | 篇数 |
|---|---|
| `kernel/` | 2 |
| `memory/` | 6 |
| 根目录 `*.md` | 3 |
| **合计（不含 archive）** | **11** |
| `archive/`（不参与检索） | 0 |
| **全库** | **11** |

> qmd 索引文件数不等于上表：collection 会忽略 `对话记录/`、`reports/`、`archive/`、`templates/`、`scripts/`。用 `qmd status` 现查，不要抄这里的数。
<!-- AUTO:STATS:END -->

---

*创建: 2026-10-28*
