# Step 11 验收报告：stamp（「谁改的」写进 frontmatter，不写文件末尾）

> 本文中的人名、硬件、路径、用户名、端口、仓库名及运行数据均为示例或脱敏内容。

> 前置问题：以后每篇笔记要不要在**末尾**追加「最后更新日期 / 模型 / 写入者」？
> 答案：要记，但记在 **frontmatter**，而且只用**替换式**写入。

## 0. 为什么是 frontmatter

**检索上两者无差别**（真库实测，qmd 全流程）：

| 场景 | 加 3 行 meta 前 | 加之后 |
|---|---|---|
| `知识库.md`（5.9KB / 2 chunk）vsearch top1 | 65% | 65%，其余排名全同 |
| `MicroVM.md`（580B / 1 chunk）vsearch top1 | 81% | 82%，排名全同 |

原因：qmd 索引整篇原文、**含 frontmatter**（索引库里 `content.doc` 开头就是 `---\ntags:…`），
所以放哪都进 BM25 与向量，区别只在「可管理性」。

**管理上末尾已经烂了**（实测抽样，92 篇带「最后更新」）：

```
9  *创建：2026-06-21 | 最后更新：2026-06-21*
8  *最后更新: 2026-07-14*                    ← 半角冒号
7  *最后更新：2026-06-21*
2  > 最后更新: 2026-08-02（合并 index_1_1 旧版索引） | 总文件数: ~100+
```

同一件事四种格式，脚本只能写四个特例；frontmatter 改的是一个键，永远只有一行。

**字段命名避坑**：库里 `author:` 已被占用（25 篇，语义是抖音原作者：`小白debug`、`玄离199`、`小勉`），
所以写入者用 `updated_by`，不能复用 `author`。

## 1. 字段约定

```yaml
---
tags: [concept]
date: 2026-12-08            # 首次入库
verified: 2026-12-08        # 结论被复核（既有约定，31 篇）
updated: 2026-12-08         # 最后修改
updated_by: dream-semantic  # agent | cron | verify | dream-semantic | 人工
model: qwen-flash           # 只有模型参与时才写（库内已有 54 篇该字段）
---
```

## 2. 命令

```bash
# 单篇 / 多篇
amk.py stamp --vault "$HOME/Obsidian Vault" --files wiki/concepts/HNSW.md \
             --by dream-semantic --model qwen-flash

# 整个目录（递归）
amk.py stamp --vault "$HOME/Obsidian Vault" --files wiki/concepts --by cron

# 只看会改什么
amk.py stamp ... --dry-run
```

- **替换式**：`updated` / `updated_by` / `model` 已存在就换值，不存在才追加到 frontmatter 末尾
- `--model` 不传 → 完全不动 `model` 字段（避免把「非模型写入」误标成某个模型）
- 没有 frontmatter 的文件**跳过并报 `no-frontmatter`**：不擅自造一个，否则正文首行会被当成 YAML
- **保留原行尾**：CRLF 文件写回仍是 CRLF，git diff 只显示改动的那 3 行（step11 有断言）

## 3. dream-apply 自动盖章

`dream-apply --yes` 写盘后，对本次 `changed` 的每个文件调用 `stamp_file(..., "dream-semantic", manifest["model"])`，
模型名取自 manifest。不想盖章加 `--no-stamp`。

副作用（可接受）：盖章后文件 sha256 变化，同一 manifest 再次 apply 会因 `sha256 不匹配` 被拒 ——
这本来就该拒（文件已被改过），不会误伤同 manifest 里未应用的其他条目（逐条独立校验）。

## 4. fixture 验收（`tests/step11`，离线）

```
════════ 1. dry-run 不落盘 ════════
  [dry-run] 6 个文件：盖章 4 · 未变 1 · 无 frontmatter 1 · 不存在 0
  PASS  dry-run 无改动
════════ 2. 真写入：6 个文件的分类结果 ════════
  PASS  a：三个字段都追加了
  PASS  a：原字段顺序保留，新键追加在末尾
  PASS  b：updated 只有一行（实际 1）
  PASS  b：旧 updated 被替换
  PASS  b：旧 updated_by 被替换
  PASS  b：旧 model 被替换
  PASS  c：无 frontmatter 未被改造（仍以 H1 开头）
  PASS  d：已一致，没有被重复追加
  PASS  e：CRLF 行尾保留
  PASS  e：字段确实写进去了
  PASS  e：frontmatter 定界符仍是 CRLF
  PASS  f：空 model 值被填上（库里 3 篇这种坏数据）
  PASS  f：不再留空 model 行
════════ 3. 幂等：再跑一次应全部 unchanged ════════
  [写入] 6 个文件：盖章 0 · 未变 5 · 无 frontmatter 1
  PASS  二次执行零改动
════════ 4. 不传 --model 时不动 model 字段 ════════
  PASS  只改 updated/updated_by，model 保持 qwen-flash 不变
════════ 5. --files 支持逗号分隔多路径 ════════
  PASS  多路径可解析
✔ Step 11 全部通过
```

## 5. 真库首跑

2026-12-08 dream-semantic 创建的 9 个概念落点页 + `wiki/concepts/_index.md` 补章：

```
[写入] 10 个文件：盖章 10 · 未变 0 · 无 frontmatter 0 · 不存在 0
git diff --stat → 10 files changed, 30 insertions(+)   ← 每篇正好 3 行，无全文 diff
```

单文件 diff：

```diff
 date: 2026-12-08
 generated_by: amk dream-semantic
+updated: 2026-12-08
+updated_by: dream-semantic
+model: qwen-flash
 ---
```

`qmd update && qmd embed` → `Embedded 11 chunks from 10 documents in 8s`；
`vsearch "HNSW 分层图 近邻搜索"` → HNSW 71% top1，与盖章前同量级。

## 6. 边界

- **历史末尾行不迁移**：92 篇已有的「最后更新：…」保持原样（批量改写 92 个文件的收益低于风险）；
  新写入一律走 frontmatter，两套并存期间以 frontmatter 为准。
- **不管内容真假**：stamp 只记「谁在什么时候改的」，不校验这个改动对不对。
- **不自动推断模型**：`--model` 必须显式传；写错了审计就失真，宁可不写。
- **无 frontmatter 的老文件要人工补**：`--files` 跑一遍会打印所有跳过项。
