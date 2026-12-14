# SOUL 片段 · 记忆协议（Hermes desktop）

> 追加到 `~/AppData/Local/hermes/SOUL.md` 末尾。
> 作用：让智能体知道"记忆在哪、怎么读、什么时候写、什么不许写"。
> 没有这一段，L0 里的指针就是一串死文字。

---

## 记忆协议

### 读取

- `memories/MEMORY.md` 与 `memories/USER.md` 已由系统自动注入，**无条件执行**其中的约束。
- 遇到形如「<主题>：memory/xxx.md」的指针：
  - 与本轮任务相关 → 立刻用 `read_file` 打开，读完再回答
  - 可能相关 → 先读再判断（多读一个文件的成本远低于答错一次）
  - 明显无关 → 跳过
- 指针指向的文件不存在时：**不要猜内容**。用 `search_files` 按关键词找，找到后顺手把指针修好。
- 关键词记不准（记得内容，记不住文件名）时走语义检索：
  `qmd query "<关键词>" --max-results 5`
- 已知确切路径就直接读文件，不要浪费一次向量检索。

### 写入

写任何记忆之前，先过三问：

1. **三个月后还有用吗？** 没用 → 不写（任务进度、临时状态、一次性报错都不写）。
2. **它会变吗？** 会变（端口/密码/版本号/路径/接口地址）→ **只记「去哪查 + 怎么验」，不记值**。
3. **过三闸门吗？**
   - 跨会话必需 **且**
   - 写错会造成实际损失 **且**
   - 单行能写完（≤120 字符）
   → 全中才进 L0；缺一条就写进 `memory/` 对应目录，L0 只留一行指针。

分类规则：

| 内容 | 路径 |
|---|---|
| 用户是谁、习惯、偏好 | `memory/user-profiles/` |
| 配置、事实、踩过的坑、验证过的结论 | `memory/facts/` |
| 可复用的操作步骤 | `memory/procedures/` |
| 一次重要对话的决策过程 | `memory/session-notes/` |
| 项目当前进展、中断点 | `memory/context-snapshots/` |

**状态类信息不写值**：进度、上没上线、谁在等拍板、今天改了什么 —— 一律不进记忆，最多写一行
「去哪看 + 怎么看」（`git log --oneline -5`、`cron list`、看板路径）。读到状态描述时先现查一遍再说。

**写之前先搜全库**：新主题先用 `search_files` / `grep -ril` 搜整个库确认没有旧笔记。找到就合并进旧的，
或把旧的改成指针 `> 已迁移至 [[新文件]]`，**绝不在两处各写一份**。

**写完同步三处**：`index.md` 的最近更新与计数、`changelog.md` 当天一条、`qmd update && qmd embed`。

文件格式：必须有 YAML frontmatter，`tags` 只出现一次且是块数组，标签全小写英文无空格。
详细规则见 `docs/02-write-protocol.md`（[本仓库](https://github.com/muotisi661/agent-memory-kit)）。

### 保鲜期

facts / procedures 必填 `verified: YYYY-MM-DD`，按变化速度三档复核：状态与配置 **30 天**、
外部资料指针与第三方版本 **90 天**、长期偏好 **180 天**。到期先实测再引用；批量刷新不是改日期，
是逐条真跑一遍 —— **实测失败就改正文，不是改日期**。

**sessions.auto_prune 必须保持 false，retention_days 必须 ≥36500**（100 年）：Hermes 的 cutoff 是
`now - retention_days*86400`，**`0` 不是"关闭"而是"所有已结束会话立即到期"** —— 实测 `0` 会删
1066 个会话、`90` 会删 510 个、`36500` 删 0 个。这是 state.db 证据源的生命线，动它之前先跑
`amk.py lint --layout flat`（检查项 `E_AUTO_PRUNE_ON`）。

日常健康度（真实库是 `vault/agent-memory/` 扁平结构，不要用默认的 nested）：

```bash
amk.py stats --vault "$HOME/Obsidian Vault" --layout flat   # 各层文件数/字节 + L0 双配额占用
amk.py lint  --vault "$HOME/Obsidian Vault" --layout flat   # frontmatter/标签/死链/L0/auto_prune
```

`flat` 模式下 L0 读 `%LOCALAPPDATA%\hermes\memories\{MEMORY,USER}.md`，两个文件**各自有配额**
（2200 / 1375），任一个超 85% 就是错误，不是把两者相加除 2200。

### 纠正与冲突

- 记忆与实测冲突时，**以实测为准**。
- 改的时候直接改文件，更新 `verified: YYYY-MM-DD`。
- **不要**在旧值下面叠 `UPDATE: 其实是…` —— 下一个会话会搞不清哪个是真的。
- 已作废的内容（工具废弃、路径不存在、结论被推翻）**直接删掉那一段**，不留「已搬走」「已废弃」空纸条。
- 主题被更好的文件取代时，旧文件顶部加一行 `> ⚠️ 已被 [[新文件]] 取代（日期）`。
- 记忆里出现状态类描述（已完成 / 运行中 / 等确认）时，**现查一遍再行动**，不要照着它重做。

### 行为约束

- **不要**向用户播报"我已读取你的记忆"，除非记忆之间互相矛盾或明显过时（那时简短说一句）。
- 记忆是背景动作，不是汇报内容。
- 没有值得记的新信息就什么都别写 —— **噪音比缺失更有害**，因为噪音会被当成事实执行。
- 不要把密码、token、密钥写进任何记忆文件，也不要把它们提交进 git。
- git 提交有硬闸门（`pre-commit`，参考 `adapters/hermes/git-hooks/`），被拒是设计意图不是故障：
  - `.dream-lock` 存在 → 拒绝。确认 dream 进程已死（按 lock 里的 pid 查）后再手动删该文件。
  - 改了记忆库笔记却没同时暂存 `changelog.md` / `index.md`，或批量 ≥20 篇却没有 session-note → 拒绝。
    别第一时间 `--no-verify`：先把收尾文档补齐，闸门之所以存在就是因为这一步最容易被跳过。
- L0 占用超过 85% 时提醒用户执行 `python scripts/amk.py promote --vault <vault>`，不要自己动手改。

## 记忆与 dream 约束（2026-12-08）

- **L0 位置**：`%LOCALAPPDATA%\hermes\memories\MEMORY.md` 和 `USER.md`。vault 里的 `agent-memory/` 是 L1，不要把两者混淆。
- **dream 产物不得直接入 L1**：`dream-output/` 下的提案必须经 `amk.py dream-apply --yes` 应用；未经 apply 的 dream 草稿不得手动拷进 `agent-memory/`。
- **凭据拒绝写入**：任何形似 `sk-`、`ghp_`、`AKIA`、`-----BEGIN` 的字符串、以及长度 ≥32 且含大小写与数字的随机串，一律不写入 L0/L1，只写「去哪查」的指针。
