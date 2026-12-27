# Agent Memory Kit · 给智能体一套不会忘事的本地记忆系统

> 一个纯文件、无云端依赖的四层记忆方法，为 **Hermes desktop** 而写。
> A file-based, vendor-neutral memory system for long-running agents.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![No Cloud](https://img.shields.io/badge/cloud-none-brightgreen)]()
[![Target](https://img.shields.io/badge/target-Hermes%20desktop-blue)]()

---

## 为什么需要它

智能体的记忆一般死在三个地方：

1. **上下文窗口塞不下** — 会话一长就压掉早期内容，用户说过的话第二次还得再说一遍。
2. **内置 memory 被当垃圾桶** — 键值记忆只有 2KB 左右的硬预算，塞满后每天都要清理，清理就得做取舍，取舍做不好就丢关键信息。
3. **云端记忆服务会走** — 付费额度耗尽、API 改版、涨价、下线。哪天返回 402，你的"记忆"就归零了。

这套方法的答案是：**把记忆分层，全部落在你自己硬盘上的 Markdown 文件里。**

- 常驻的那一小块（2KB）只放"不知道就会做错事"的东西，每次会话无条件注入。
- 其余全部沉到文件系统，需要时精确读取。
- 关键词记不准时，用本地语义索引兜底。
- 云端彻底不需要。

在真实的日常使用中跑了四个月、跨会话 300+ 次：内置记忆占用从 95% 降到 28%，同时记忆总量增长了 10 倍。

---

## 四层模型

```
┌──────────────────────────────────────────────────────────────┐
│ L0  KERNEL 内核记忆          每次会话 100% 注入 · ≤2200 字符   │
│     身份锚点 / 硬性约束 / 环境关键路径 / 指针                  │
│     载体：Hermes 的 memories/MEMORY.md + USER.md + SOUL.md     │
└──────────────────────────┬───────────────────────────────────┘
                           │ 指针 ("X：memory/facts/x.md")
                           ▼
┌──────────────────────────────────────────────────────────────┐
│ L1  VAULT 结构化知识库       按需读取 · 无上限                 │
│     Markdown + YAML frontmatter，按用途分目录                  │
│     user-profiles/ facts/ procedures/ session-notes/          │
└──────────────────────────┬───────────────────────────────────┘
                           │ 索引
                           ▼
┌──────────────────────────────────────────────────────────────┐
│ L2  INDEX 语义索引           模糊召回 · 本地向量               │
│     qmd / Smart Connections / 任何本地 embedding               │
└──────────────────────────┬───────────────────────────────────┘
                           │ 归档
                           ▼
┌──────────────────────────────────────────────────────────────┐
│ L3  ARCHIVE 原始归档         仅回溯 · 从不注入                 │
│     会话日志、cron 输出、历史快照                              │
└──────────────────────────────────────────────────────────────┘
```

关键不在"分四层"，而在**层间怎么流动**：

| 方向 | 触发条件 | 动作 |
|---|---|---|
| 上升 L1→L0 | 跨会话必需 **且** 写错会造成实际损失 **且** 单行能写完（≤120 字符） | 写成一行内核条目 |
| 下沉 L0→L1 | L0 占用 >85% **或** 条目 >200 字符 **或** 含具体配置值/步骤 | 拆到 L1 文件，L0 只留路径指针 |
| 丢弃 | 易腐值 / 一次性状态 / 可从代码推导 / 任务进度 | 不写进任何层 |
| 召回 | 遇到指针 **或** 关键词记不准 | 读 L1 精确路径，读不到再走 L2 |

> 上升那三条必须同时成立，缺一条就不配进 L0 —— 这就是后文反复提到的**三闸门**。

## 八条铁律

整套方法浓缩成八条，改自己的记忆协议时可以直接照抄（第 4 条把目录名换成你自己的）：

| # | 铁律 | 一句话理由 |
|---|---|---|
| 1 | **现成工具优先** | 体检/下沉用 `amk.py`，语义检索用 qmd，别每次手搓脚本 |
| 2 | **三闸门** | 跨会话必需 + 写错有损失 + 单行可表达，缺一条就下沉 |
| 3 | **易腐值不记值** | 端口/密钥/版本只写「去哪查 + 怎么验」，实测优先于文档 |
| 4 | **白名单防御** | 自动整理任务必须写死保护目录，否则它会把记忆当普通笔记搬走 |
| 5 | **改动后校验指针** | 改名/移动后跑 lint 或全文比对裸路径，失效指针比没有指针更糟 |
| 6 | **状态不手写，用时现算** | 进度/上线/等拍板不进记忆，最多留「去哪看 + 怎么看」 |
| 7 | **每条带保鲜期** | `verified` 按 30/90/180 天三档复核；到期先实测，别刷日期 |
| 8 | **硬闸门 > 软提示** | 「记得写收尾文档」只写在提示词里就会静默失效，落到 `pre-commit` 才算数 |

第 7 条附带的写法约束：**改错改写原句、作废直接删**（git 有历史），不追加 `UPDATE` 补丁小节，
也不留「已搬走」空纸条 —— 这类补丁会让下一个会话分不清哪个值是真的。

完整规则见 [docs/03-promotion-demotion.md](docs/03-promotion-demotion.md) —— **这一篇是整套方法的核心，别跳过。**

---

## 5 分钟上手

> 下文路径里的 `$HOME/Obsidian Vault` 只是示例 —— 换成你自己的知识库路径即可。
>
> 本文中的人名、硬件、路径、用户名、端口、仓库名及运行数据均为示例或脱敏内容。
> 只想试试的话用 `--vault ./demo-vault`。

```bash
git clone https://github.com/muotisi661/agent-memory-kit.git
cd agent-memory-kit

# 1. 在你的知识库里初始化四层结构
python scripts/amk.py init --vault "$HOME/Obsidian Vault/memory-root"

# 2. 体检
python scripts/amk.py lint --vault "$HOME/Obsidian Vault/memory-root"

# 3. 生成会话启动上下文包
python scripts/amk.py boot --vault "$HOME/Obsidian Vault/memory-root"
```

`init` 之后：

```
memory-root/
├── kernel/
│   ├── KERNEL.md            # L0：内核记忆（硬上限 2200 字符）
│   └── user.md              # L0：用户最小集
├── memory/
│   ├── user-profiles/       # L1：完整画像
│   ├── facts/               # L1：事实、配置、踩坑
│   ├── procedures/          # L1：可复用流程
│   ├── session-notes/       # L1：会话摘要
│   └── context-snapshots/   # L1：项目状态快照
├── archive/                 # L3：原始归档
├── index.md                 # 总索引
└── changelog.md             # 变更日志
```

然后把记忆协议贴进 Hermes 的 `SOUL.md`，详见 [docs/07-adapters.md](docs/07-adapters.md)。
现成的片段：**[adapters/hermes/SOUL-记忆协议.md](adapters/hermes/SOUL-记忆协议.md)**

### 两种目录布局：nested 与 flat

`init` 默认生成上面那种 **nested**（`kernel/` + `memory/`，适合给 agent 独占的独立记忆库）。

如果你的记忆库只是 Obsidian 库里的一个子目录，目录名本身就是分类桶，用 **flat** 更省事：

```
<vault>/
├── agent-memory/
│   ├── facts/  procedures/  session-notes/  user-profiles/
│   ├── changelog.md
│   └── index.md
└── …（笔记库的其余内容）
```

flat 布局下 `lint` / `stats` 要显式带 `--layout flat`，L0 指向宿主自己的 MEMORY.md：

```bash
amk.py lint  --vault "$HOME/Obsidian Vault" --layout flat
amk.py stats --vault "$HOME/Obsidian Vault" --layout flat --l0-path "$HOME/.config/hermes/memories/MEMORY.md"
```

忘了带 `--layout flat` 时，`lint` 会按 nested 去找 `kernel/KERNEL.md`，报「L0 缺失」——
不是库坏了，是布局参数没给。

---

## 存储层：两种形态，方法一样

L1 只是一堆 Markdown，放哪都行。按"要不要人也看"来选：

| | 纯目录 | **Obsidian** |
|---|---|---|
| 智能体读写 | ✅ | ✅ |
| 人能浏览 / 编辑 / 手机看 | ❌ | ✅ 图形界面 + 图谱 + 双链 |
| 额外依赖 | 零 | Obsidian + 2 个插件 + 本地端口 |
| 故障面 | 小 | 多（插件、端口、索引、同步冲突） |

- **只要智能体自己用** → 纯目录，`amk.py init --vault <任意路径>` 就完事。
- **需要人也在里面翻** → 走 Obsidian：[docs/09-obsidian.md](docs/09-obsidian.md)
  有完整的落地流程（库放哪、装哪两个插件、怎么接 MCP、索引两条路、以及 Obsidian 特有的
  7 个坑：改名断指针、Linter 重排 frontmatter、"索引建了但向量是 0"、"索引更新过了 ≠ 索引干净"、
  回收站差异、整理任务吃掉记忆目录、国内网络两个卡点）。

---

## CLI

单文件、零第三方依赖、Python 3.9+。

| 命令 | 作用 |
|---|---|
| `amk.py init --vault PATH` | 初始化四层结构 + 模板（幂等，不覆盖已有文件） |
| `amk.py lint --vault PATH` | 体检：frontmatter、标签、死链、空壳、空向量、L0 占用率；`--fix` 安全修 frontmatter |
| `amk.py fmcheck --vault PATH` | frontmatter 硬错误专项：重复 key、块未闭合、`tags` 不是列表或含非法字符；比 `lint` 更严，适合 CI 或 `--fix` 后复验 |
| `amk.py boot --vault PATH` | 生成可直接注入的上下文包（L0 全文 + 索引清单） |
| `amk.py promote --vault PATH` | 把过长的 L0 条目下沉到 L1，替换成指针（`--dry-run` 预览） |
| `amk.py stats --vault PATH` | 各层文件数 / 字符数 / 占用率 / 最近更新 |
| `amk.py archive --vault PATH --file F` | 一次性内容归档到 `archive/YYYY-MM/` |
| `amk.py gc --vault PATH [--apply]` | 按**文件名日期**回收过期流水（默认 `reports` >30 天）：只 move 到 `archive/reports/`、**永不删**，无日期文件原地不动；默认 dry-run（有过期项退出码 1） |
| `amk.py audit-entities --vault PATH` | 实体抽取审计：每篇 fact 的实体 → state.db 命中的 top 会话 |
| `amk.py dream --vault PATH` | 离线纠错：历史会话里的对立值 → 提案（只写 `<cwd>/dream-output/`，不碰 L1；可用 `--out` 或环境变量 `AMK_DREAM_OUT` 改输出目录） |
| `amk.py dream-apply RUN --yes` | 应用提案（默认 dry-run，校验 sha256，`--only p001` 可选条） |
| `amk.py dream-status --vault PATH` | 提案 pending/applied 状态 + 锁 + 最新 runtime 摘要 |
| `amk.py verify --vault PATH` | **状态实测**：路径/命令/端口/配置此刻是否成立 → `dream-output/runtime-<date>.md` |
| `amk.py dream-semantic --vault PATH` | **语义层 dreaming**：断链补缺口（改链/建落点页）+ 目录 wiki 索引 → `dream-output/`，可 apply |
| `amk.py refresh-index --vault PATH` | 现算统计数字并刷新 `README.md`/`index.md`/`reports/README.md` 的 AUTO 标记块（默认只检查，过期退出码 1） |
| `amk.py stamp --vault PATH --files X --by WHO [--model M]` | 把 `updated`/`updated_by`/`model` 写进 frontmatter（替换式，绝不追加；`dream-apply` 会自动调用） |

> 三个 dreaming 子命令的默认输出目录是**当前工作目录下的 `dream-output/`**（可用 `--out` 或
> `AMK_DREAM_OUT` 覆盖）。这样仓库里不含任何本机绝对路径；cron 里想固定位置，在提示词中显式传 `--out`。

```bash
# 每周（或交给 cron；实测 dream 0.4s · verify 0.4s · dream-semantic 23s）
amk.py lint --vault "$VAULT"                    # 结构体检（AUTO 统计块过期也会报）
amk.py dream --vault "$VAULT" --lookback 30d    # 会话证据 → 提案
amk.py verify --vault "$VAULT"                  # 本机路径/端口/命令此刻成不成立
amk.py dream-semantic --vault "$VAULT"          # 断链补缺口 + 目录索引
amk.py dream-apply <run-dir> --yes              # 逐条看 reason 再应用（唯一写 L1 的路径）
amk.py refresh-index --vault "$VAULT" --write   # README/index 的统计数字现算回写

# 按需
amk.py promote --vault "$VAULT"                 # L0 到 85% 时
amk.py boot --vault "$VAULT" --query "上次那个部署脚本放哪了"
amk.py stamp --vault "$VAULT" --files X --by agent   # 手工改过文件后补 updated/updated_by/model
```

### dream / verify / dream-semantic 的分工

对应 Anthropic「components of agent memory」里的 dreaming：三种子命令各管一种「证据」，互不合并。

| | `dream` | `verify` | `dream-semantic` |
|---|---|---|---|
| 证据 | 历史会话（state.db，离线） | 此刻本机（`netstat` / `which` / `Path.exists()`） | 笔记互链结构 + 库内正文 |
| 判什么 | 端口 / 版本有没有对立值 | 路径 / 命令 / 端口 / 配置值现在成不成立 | 断链该改指哪、缺页要不要建、目录索引长什么样 |
| 用模型 | 不用（正则 + 数值比对） | 不用（探针） | 用（OpenAI 兼容网关，默认本地 FreeLLMAPI） |
| 产物 | `dream-output/<run>/manifest.json`，可 apply | `dream-output/runtime-<date>.md`，**不可 apply** | `dream-output/<run>/manifest.json`，可 apply |
| 是否刷新 `verified` | apply 时由人决定 | **从不**（实测只证明单个值今天对） | 不涉及 |

`verify` 的命令白名单写死在代码里（四个 `probe_*` 函数），笔记正文只提供参数；它不执行笔记里的
任何字符串。想让它成为「每天跑一次」的轻量检查是安全的，让它和 `dream` 合并则不是。

`dream-semantic` 的两条安全底线（模型是弱模型，不能靠提示词自律）：

- **候选由代码给，答案必须落回候选**：模型只能从 `sem_candidates()` 算出的清单里挑，挑不回去就是 keep。
- **新页默认是「提取式落点页」**：正文全是代码从库里摘的原句，模型只负责判断「该建哪页」。
  `--llm-page` 才让模型整篇写，且要过五道校验（frontmatter 非空 / tags 全小写 / 有 H1 / 回链都在库里 / 不自链接）。
- **落点页不能自我增殖**：`auto-stub` 页不计入断链引用数（`min_hits` 只按正常笔记算），也不当摘录素材。
  否则摘录里的链接会把目标反复抬过门槛 —— 新建页喂出更多新建页。实测 9 个落点页当前贡献 0 条引用，
  这条是堵未来风险的保险。

`promote` 的安全设计：

- 含「必须/禁止/安全/密码/删除」等**保护词且不超过 200 字**的条目**绝不下沉**
- 保护词但超长的条目 → 只警告，交给人判断
- 支持 `--dry-run`，先看计划再动手
- 下沉前自动记录 `changelog.md`

---

## 常见反模式

完整 16 条见 [docs/06-antipatterns.md](docs/06-antipatterns.md)，这里挑最容易命中的 8 条：

1. **"文档写了架构" ≠ "系统在跑"** — 技能/文档描述得再完整，也必须实测路径下真有文件。
2. **自动整理任务会吃掉记忆目录** — 任何"自动归类/去重"的定时任务都必须配白名单，否则它会把 `memory/` 当普通笔记挪走。
3. **索引"成功"但向量是空的** — 嵌入配置错了也返回成功，`vec: []` 是假成功，必须抽查维度。
4. **易腐值写死就废** — 端口、密码、版本号三个月后全错，而且会被后续会话当真。
5. **L0 当垃圾桶 → 满了 → 什么都记不住** — 硬预算会逼你做取舍，所以取舍规则必须提前定，而不是满了再想。
6. **云端记忆 402** — 本地可迁移性不是洁癖，是备份方案。
7. **同一件事存了两份，去重任务说"不是重复"** — 换措辞、换文件名的重复页相似度只有 0.3–0.7，自动阈值永远抓不到；掉进同一个坑的还有"密钥速查表"（记的 key 早过期了）。
8. **把状态写进记忆 → 做完的活被重做** — "已完成/运行中/等确认"写下的当天就开始过期；只写「去哪看 + 怎么看」，读到就现查。

---

## 和别的方案比

| | 内置键值记忆 | 云端记忆服务 | 向量数据库 | **本方案** |
|---|---|---|---|---|
| 容量 | ~2KB | 服务商定 | 大 | L0 2.2KB + L1 无限 |
| 成本 | 免费 | 按量付费 | 自建/托管 | 免费 |
| 隐私 | 本地 | 上传 | 看部署 | 全本地 |
| 可读可改 | 否 | 否 | 否 | **纯 Markdown，可 diff** |
| 换模型/换工具 | 被绑定 | 被绑定 | 部分 | **文件跟着你走** |
| 人肉可维护 | 否 | 否 | 否 | **Obsidian 直接打开** |

它不是替代向量库，而是把向量库降级成**可选的召回兜底**：
90% 的记忆访问是"我知道它在哪，去读那个文件"，只有剩下 10% 才需要模糊搜索。

---

## 它不做什么

- **不提供记忆服务**。没有数据库、没有守护进程、没有 API。就是一个目录加一个 CLI。
- **不做自动总结**。什么时候记、记什么，由智能体按 `docs/02` 的协议判断。自动总结会往记忆里灌噪音。
- **不绑定 Hermes**。L0 放哪各家不同（Hermes 用 `MEMORY.md`，Claude Code 用 `CLAUDE.md`），但 L1/L2/L3 通用。
- **不做整库重写**。整理一律增量：补断链落点页、刷新统计数字、给改动过的文件盖时间戳。不会生成"整理后的新记忆"去覆盖你手写的笔记 —— 那样会丢掉人的排版和措辞。

---

## 设计取舍

要动这套东西之前，先知道这几个决定是故意的：

- **整理只做判断，不让模型写正文**。模型自由生成记忆页会编（实测会写出库内根本不存在的东西）；
  落点页正文一律是库内原文摘录，模型只回答「建哪一页 / 改哪条链」。
- **文档里的数字不手写**。篇数、占用率这类数字写进 `<!-- AUTO:STATS -->` 块由脚本现算；
  手写必然过期，而且过期了没人会注意到。
- **「谁改的」写 frontmatter，不写文件末尾**。末尾写法会破坏 `## 相关` 列表、格式很快裂成好几种；
  frontmatter 能被属性面板筛选、被脚本精确读写，检索上并无差别。
- **落点页不能自我增殖**。自动生成的摘录页不计入断链引用数、也不当摘录素材，
  否则它们互相引用就能把任意目标「抬」过门槛。

## 目录

```
docs/       方法论 01-10（架构/写入/升降级/启动/维护/反模式/接入/迁移/Obsidian/Dead Ends）
scripts/    amk.py 单文件 CLI
adapters/   Hermes desktop 接入片段：SOUL 协议、cron 提示词、L0 示例；git-hooks/ 提交硬闸门
examples/   脱敏样例 vault，可直接 lint 跑通；patches/ 下有认知墓碑（Dead Ends）参考补丁
tests/      回归测试 step7-13：dream 端到端 / verify 只读性 / 语义层落点页 / AUTO 统计块 / stamp / auto-stub 防增殖 / git 硬闸门
AGENTS.md   给 agent 的 clone 后须知（装闸门 + quotepath + 怎么跑回归），人读 README 就够
```

### 跑回归测试

```bash
cd tests/step7 && ./rebuild.sh && ./run-step7.sh    # step8-11 同样：先 rebuild.sh 再 run-step*.sh
cd tests/step12 && ./run-step12.sh                  # step12 自己造 fixture，没有 rebuild.sh
cd tests/step13 && ./run-step13.sh                  # git 闸门：八拦五放，自带临时仓库
```

fixture 全是脚本现场造的临时 vault（已被 `.gitignore` 排除），仓库里只有测试脚本本身；
`step9` 带 `fake_gateway.py`，跑语义层不需要真模型。

建议阅读顺序：`README` → `docs/01` → `docs/03` → `docs/02` → `docs/07`
→（选了 Obsidian 的话）`docs/09` →（长会话场景）`docs/10` → 其余按需。

## License

MIT。方法随便用。唯一需要按自己习惯调的是升降级阈值（`docs/03` 文末有推荐值）。

版本变更见 [CHANGELOG.md](CHANGELOG.md)。
