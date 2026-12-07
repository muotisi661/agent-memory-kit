# Step 7 验收报告：dream 端到端

日期：2026-12-08 ｜ 复跑：`cd tests/step7 && ./rebuild.sh && ./run-step7.sh`

> **Step 7 验证的是机制。** 真库当前 `0 contradicted / 0 stale / 29 unverifiable` 是能力边界的结果
> （Phase 3 只覆盖「端口 / 版本」两类声明），不是「dream 已验证 29 篇都没问题」。C 方案（状态实测）
> 落地前，dream 对 79% 的 config_list 型 fact 不产出提案。

## 1. fixture 设计（可重放，非一次性道具）

`tests/step7/rebuild.sh` 每次从零生成独立的迷你 vault + sqlite，生成物在 `.gitignore` 里：

| # | 文件 | 声称 | 证据（独立 state.db） | 判定 |
|---|---|---|---|---|
| 1 | `test-contradicted.md` | `freellmapi` 端口 **8080** | tool：`listening on port 3001` | contradicted / high |
| 2 | `test-copy.md` | `tallybook` 端口 **8080** | 唯一会话用 `read_file` 读过本文全文 | unverifiable / low(抄写) |
| 3 | `test-loop.md` | `ledgerd` 端口 **7890** | 唯一「证据」是另一篇旧笔记的副本（8080） | unverifiable / low（笔记副本已排除） |
| 4 | `test-stale.md` | `qmd` 版本 **v2.5.0** | user（晚于 note）：`qmd version v2.5.3` | stale / medium |

四条覆盖：值比对（contradicted）、新旧值判定（stale/medium）、置信度降级（low(抄写)）、
循环证据防护（note_copy 排除）。

### 循环证据：fixture 3 的价值

修 `is_note_copy()` 之前，第 3 条会判成 **contradicted（8080 ≠ 7890）** —— 拿另一篇笔记的旧副本
否定本篇。这正是「笔记 A 说 7890 / 笔记 B 展示旧版 8080 → 互相否定」的最小复现。

修后判定链：唯一证据 `tool_name=read_file` → 排除 → `note_copy_hit=True` → note 写
「（部分证据是笔记副本，已排除）」。不静默丢弃。

`state.db` 结构与真库对齐 —— `tool_calls` 只出现在 `role='assistant'` 行，是 JSON 数组：

```json
[{"id":"call_copy01","type":"function",
  "function":{"name":"read_file","arguments":"{\"path\":\".../test-copy.md\"}"}}]
```

role=`tool` 的行 `tool_name` 有值、`tool_calls` 为空，`content` 是工具输出。这是造 fixture 2 前
先查真库 `SELECT tool_calls FROM messages WHERE tool_name='read_file'` 得到的实际形状。

## 2. 实际判定结果

```
contradicted 1 · stale 1 · unverifiable 1
p001 test-contradicted.md      contradicted  high        claim=8080
p002 test-copy.md              unverifiable  low(抄写)     claim=-
p003 test-stale.md             stale         low         claim=v2.5.0
```

### 与期望的两处差异（都是设计约束，不是缺陷）

**① `stale` 只能是 `low`，拿不到 `high`。** 判定链是 `role='tool' → contradicted`、
`role='user' 且晚于 note → stale`，而 confidence 规则（D2）规定 **user 不参与可信度提升** ——
用户陈述「qmd 升到 v2.5.3 了」不足以为「运行时事实」。要 stale/high 必须放宽 D2，不建议。

**② 原本期望 `unverifiable / low(抄写)` 在旧代码下产不出来。** 旧版 unverifiable 分支把
confidence 写死成 `low`，抄写标记只存在于 `contradicted`/`stale` 路径。已补 `copy_hit` 标志
（本 note 是否有实体只剩抄写候选），unverifiable 时输出 `low(抄写)` 并在 note 里注明。

## 3. 人工审核记录

审核是逐条看证据原文，不是「代码说对就对」。

| id | 结论 | 理由 |
|---|---|---|
| p001 | **accept** | 证据 message #2 是 `role=tool` 的进程输出 `freellmapi server started, listening on port 3001`，与 fact 的 8080 直接矛盾。tool 输出是运行时事实，可信 → 改。 |
| p003 | **accept（不 apply）** | 证据是 user 陈述，值与 fact 矛盾（v2.5.3 vs v2.5.0）但来源可信度不足（D2 不给 high）。作为 stale/low 保留待人工确认，本轮不写。 |
| p002 | **无需审核** | unverifiable 不产出 `proposed_edit`。原因合理：唯一候选会话是读过本文全文的抄写型，它的「命中」是抄写完整度不是使用证据。 |

## 4. apply 精确性（前后 git diff）

`vault` 是独立 git 仓库，apply 前后跑真 `git diff`：

```diff
$ git -C vault status --porcelain      # apply 前
（空）

$ python ../../scripts/amk.py dream-apply <run> --only p001 --yes
待应用 1 条：
--- p001 agent-memory/facts/test-contradicted.md (contradicted/high)
  - `freellmapi` 的端口是 8080。
  + `freellmapi` 的端口是 3001。
✔ p001 已写入 agent-memory/facts/test-contradicted.md
改了 1 个文件：agent-memory/facts/test-contradicted.md
未做任何 git 操作。

$ git -C vault diff
diff --git a/agent-memory/facts/test-contradicted.md b/agent-memory/facts/test-contradicted.md
@@ -7,7 +7,7 @@ verified: 2026-11-01
-`freellmapi` 的端口是 8080。
+`freellmapi` 的端口是 3001。

$ git -C vault status --porcelain      # apply 后：只有目标文件
 M agent-memory/facts/test-contradicted.md

$ ls vault/.dream-lock → 不存在（已释放）
$ dream-status → pending 2 / applied 1
```

只改目标那一行；`--only p001` 保证 p003 仍是 pending；无 `.dream-lock` 残留；无 `out/` 文件混进 vault。

## 5. 只读校验

apply 之前，`dream` 跑完 `git -C vault status --porcelain` 为空 —— 整个扫描 / 判定 / 提案阶段
对 vault 零写入。物理保证在 `dream_safe_write()`：目标路径中含**名为** `agent-memory` 的目录段
→ 直接 `RuntimeError`（不是靠 prompt 自律）。

## 6. stats / lint（`--layout flat`）

```
$ python ../../scripts/amk.py stats --vault vault --layout flat
agent-memory/facts                   3       658
合计                                   3       658
L0 MEMORY.md [██████████████████··] 2002/2200 = 91%
L0 USER.md   [█████████████████···] 1170/1375 = 85%

$ python ../../scripts/amk.py lint --vault vault --layout flat
  ✘ L0 MEMORY.md：2002/2200 字符（91%） — 超过 85%，执行 amk.py promote
  ✘ L0 USER.md：1170/1375 字符（85%） — 超过 85%，执行 amk.py promote
  ! 非标准标签 ['test'] ×3
扫描 3 个文件 · 错误 2 · 警告 3 · 修复 0
```

不报「缺 kernel/KERNEL.md」（flat 布局没有 kernel 层）—— 这是 Step 5 的验收点。

## 7. 本轮修掉的 4 个真 bug

在 kit 内跑 fixture 时逐个撞出来，都是会污染真实判定的问题：

| bug | 症状 | 修法 |
|---|---|---|
| `dream_safe_write` 用子串判 L1 | `.../agent-memory-kit/tests/...` 被误拦成「写 agent-memory/」 | 改成目录段相等 `any(part == "agent-memory" for part in path.parts)` |
| 脚本主体名字被路径抢走 | `` `freellmapi` 的端口是 8080。服务目录 `<PROJECT_DIR>/freellmapi/` `` → subject = `Hermes` | `claim_subject` 只看「端口/版本」**之前**的部分 |
| unverifiable 不携带抄写标记 | 全抄写候选的 fact 显示 `low`，看不出是「证据不可用」还是「没扫到」 | 补 `copy_hit` → `low(抄写)` + note 注明 |
| 抄写检测不能识别 fixture | — | 无 bug：确认 `tool_calls` 只在 `role='assistant'` 行后，fixture 与真库结构对齐即生效 |

另有 3 个是 Step 4 收尾修的（`IP:PORT` 取到 127、`export` 里的 `port`、年份当端口）。

## 8. 能力边界（必须和「Step 7 通过」一起读）

```
Phase 3 只判：端口 / 版本
真库 29 篇：contradicted 0 · stale 0 · unverifiable 29
```

这句话的正确读法是「29 篇里没有能被这个版本判定为过时的声明」，不是「29 篇都验证过了」。

现在判不了的（真库里占多数）：

| 类型 | 例子 | 应该怎么做 |
|---|---|---|
| 表格行无修饰词 | `\| 端口 \| 9900 \| 9900 \|` | 主语在表头，行内文本里没有 |
| 非数值事实 | 「终端默认是 PowerShell 7」 | 需要语义理解 |
| 路径存在性 | 「装在 `<TOOLS_DIR>\czkawka`」 | 直接 `Path.exists()` |
| 命令可用性 | 「`mihomo` 在 `/usr/local/bin`」 | `which` / `Test-Path` |
| 配置值 | 「`allow-lan` false」 | 读配置文件比对 |

后四行属于 **C 方案（状态实测）**：证据是实时跑出来的，不是历史会话。

详见 `agent-memory/facts/dream能力边界与待办.md`（含「循环证据」待办：tool 消息里的
`read_file` 笔记副本不是运行时证据，需标 `note_copy` 降级）。
