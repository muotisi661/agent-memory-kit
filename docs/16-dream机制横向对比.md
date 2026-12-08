# Dream 机制横向对比（2026-12-08 检索）

> 目的：为 `agent-memory-kit` 的三套 dreaming 找参照系，看清哪些设计别人已经做过、哪些我们独有、哪些我们缺。
> 数据来源：GitHub Search API + 各仓库 README 原文。star 数为检索当时值，仅代表关注度。
> 未通读源码的项目在表中标「仅 README」。

## 1. 参考系（权威定义）

**Anthropic — Dreams（Claude Managed Agents，research preview，2026-05 发布）**
`platform.claude.com/docs/en/managed-agents/dreams`

- 一个 dream 是**异步 job**：输入 = 1 个 memory store + 1~100 条 sessions
- 输出 = **另一个** memory store；**输入 store 永不被修改**
- 可传 `model` 和 `instructions`（例："Focus on coding-style preferences; ignore one-off debugging notes."）
- 解决的问题写得很直白：agent 增量写入会累积重复、矛盾、过期条目

同系列文章《The components of agent memory》是本项目的理论来源。

**学术底**：Letta / UC Berkeley《Sleep-time Compute: Beyond Inference Scaling at Test-time》(arXiv:2504.13171) —— 「空闲算力用来整理记忆」的原始论证。

## 2. 开源实现清单

### 2.1 通用向（与 agent 框架解耦）

| 项目 | ★ | 定位 | 核心机制（README 口径） | 触发 |
|---|---|---|---|---|
| `mvplab-ai/agentdream` | 41 | 明说「Anthropic Dreams 的开源复刻」 | `load(read-only) → redact secrets → 限长 → consolidate → verify → insights → 写新 store + report`；accept 才应用，先备份，可 `restore`；支持 `--only / --types / --min-confidence`；**可完全无模型**（确定性启发式） | 手动 CLI |
| `vincx2000/opendreams` | 11 | 跨框架 consolidation，输出 `AGENTS.md` | `TRACE → REFLECT(每会话1次LLM) → CONSOLIDATE(N 反思+当前记忆→add/modify/deprecate) → MEMORY(版本化,幂等标记)`；**带 eval：15 任务 92%→96%** | 手动 `opendream` |
| `ldclabs/anda-brain` | 90 | 知识图谱 + 「睡眠」维护 | 三个 agent：Formation / Recall / **Maintenance**（合并事件成知识、审矛盾、重查依赖、审保留期）；强调**时间线**（谁取代了谁）+ 证据 + 信念状态 | 后台队列 |
| `slow-stack/mneme` | 273 | DeepSeek Harness 插件 | `autoDream` 空闲时合并重复、压缩陈旧、归档过期；**矛盾先冻结、并排摆在状态页等人裁决**；SQLite 正本 + 10 份手改 Markdown 镜像，手改优先 | 空闲/定时 |
| `yantrikos/yantrikdb-server` | 183 | 认知型记忆库 | 合并重复 / 检测矛盾 / 淡出陈旧（仅 README） | 服务内 |
| `GuyMannDude/mnemo-cortex` | 162 | 认知协处理器 | 持久召回 + 语义检索 + 夜间整合（仅 README） | 夜间 |
| `xuiltul/animaworks` | 269 | 组织级 agent 记忆 | 「会生长、巩固、遗忘」的脑式记忆（仅 README） | 后台 |
| `TiMEM-AI/TiMEM` | 193 | 论文型 | Temporal-Hierarchical Memory Consolidation（仅 README） | — |
| `smixs/autograph` | 82 | **Obsidian vault 专用** | `schema.json` 定义卡片类型/目录/状态/**衰减速率**；脚本做放置、**修复 wiki-link**、**按身份合并重复实体**、Ebbinghaus 衰减降级、生成 MOC 索引、健康分；in-place 更新 + 旧值进 `## History` | 命令 / skill |

### 2.2 Hermes 生态（同运行环境）

| 项目 | ★ | 定位 | 核心机制 | 触发 |
|---|---|---|---|---|
| `itpartypattaya/hermes-dreaming` | 41 | Hermes 插件，OpenClaw dreaming 风格 | **确定性脚本，不调 LLM**；协证（同一事实在不同日期被人类提到才算）；六维评分 + 协证门；筛查（凭据/提示注入隔离）；**wake gate**：无事可做输出 `{"wakeAgent": false}` 不唤醒模型；**loss guard**：记忆大比例消失/长条目腰斩时告警并点名；`memory_pressure`：接近 char limit 也算「有事」 | 每晚 cron |
| `victorhurchella/hermes-somnia` | 0 | Hermes 插件 | Light / REM / Deep 三阶段；默认产出**「判断标准」（insights）而非事实**；需 **2 天、2 个会话、不同句子**（代码校验，非模型）；**用户批准才写入**；只淘汰自己写过的条目，手写条目永不触碰；Pareto/Lindy/Occam/Feynman 四个可开关原则 | 每晚 cron + 桌面页审批 |
| `xiaogege6697/dream-skill` | 0 | 中文文档型 skill | 仿睡眠 6 阶段（入睡校准→慢波巩固→REM 关联→稳态瘦身→类淋巴冲洗→髓鞘化→清醒回忆）；**shasum 快照做回滚锚**；默认 `mv` 到 `trash/日期/` 而非 `rm`；过时标 `stale` 不删；高危动作列清单等确认；**明确反对 cron，主张手动触发** | 手动（说「做梦」） |

### 2.3 大项目（未细读，仅记录量级）

`MIRIX` 3527★、`MemOS` 12594★、`EverOS` 14064★、`BAI-LAB/MemoryOS` 1635★、`MemTensor/MemOS` —— 均为「记忆操作系统」级项目，重心在检索与多 agent 共享，consolidation 只是其中一个模块。本报告不对其机制下结论。

## 3. 逐维度对比

| 维度 | Anthropic Dreams | agentdream | hermes-dreaming | hermes-somnia | autograph | dream-skill | **本项目** |
|---|---|---|---|---|---|---|---|
| 证据源 | store + 会话 | store + 会话 | 会话（按天协证） | 会话（用户原话） | vault 自身 | 会话/日志 | **会话、本机实测、笔记互链（三条独立）** |
| 产物 | 新 store | 新 store + 报告 | 提案（agent 用 memory 工具落地） | 提案 → vault 笔记 | in-place 改写 vault | diff 报告 | **manifest + proposal.md，`dream-apply` 落地** |
| 模型参与 | 指定模型做全部 | 可选（无模型也行） | **不用** | 是（辅助模型） | 不用（脚本） | 是 | **只有 dream-semantic 用，且只做判断** |
| 防幻觉 | 靠模型 | `verify` 阶段 + 引用到行号 | 协证 + 筛查 | 逐字比对用户原话 | schema 约束 | 「绝不编造」靠红线 | **候选由代码给、答案必须落回候选、正文提取式、五道校验** |
| 输入是否可变 | **不可变** | 不可变（accept 才写） | 不可变 | 需批准 | 可写（in-place） | 可写（有快照） | **不可变，唯一写入口是 apply** |
| 回滚 | — | 备份 + `restore` | — | 审批队列 | `## History` | shasum 快照 + trash/ | **git + 旧 manifest 二次 apply 拒绝 + sha256 校验** |
| 去重 | 合并重复 | 合并重复 | 同名/词干三向匹配 | 合并 | **按身份合并实体** | 去重合并 | **只做「归一化同名」改链，不做实体合并** |
| 矛盾处理 | 最新值替换 | report 里标 `conflicts` | `conflicts` 单独列出 | — | 覆盖当前值 + 旧值进 History | 标 stale | **只做数值对立（端口/版本），无语义矛盾** |
| 衰减/遗忘 | 有（过期替换） | 有（stale） | 有过期（日期事件） | 有（淘汰自写条目） | **Ebbinghaus 模型** | 标 stale 不删 | **无** |
| 静默/唤醒门 | — | — | **`{"wakeAgent": false}`** | 空夜是正常结果 | — | 手动 | cron 里有 `[SILENT]`，但脚本层不判 |
| 效果评测 | 内部 | — | — | `bench.md` | 299 tests | `evals.json`（场景回归） | **只有工程回归，无效果评测** |

## 4. 我们的位置

### 4.1 独有（别人没做的）

1. **三套证据分离且不合并**。别人都是「store + 会话」一条链（Dreams 官方也是）。我们把「本机此刻实测」独立成 `verify`，
   证据源是 `netstat` / `Path.exists()` / `--version`，与「模型说了什么」彻底隔离 —— 这是 `docs/13` 的核心论点，检索到的项目里没有对应物。
2. **模型只做判断题**。agentdream / opendreams / mneme 都是让模型生成整理后的内容。我们实测 qwen-flash 自由写 800 字会编
   （「Cursor 内置 frontmatter 修复工具」），所以改成提取式落点页：正文由代码摘原文，模型只回答「建哪页」。
3. **索引里的统计数字现算**（`refresh-index` + `AUTO` 块）。所有项目都在管「记忆内容」，没人管「文档里的数字」。
   这是最容易腐化又最没人看的一层（README 一个月就把 30 写成 45）。
4. **写入溯源**（`stamp`：`updated` / `updated_by` / `model`）。检索到的项目没有把「谁在什么时候用什么模型改的」当一线数据保存的。

### 4.2 差距（值得抄的）

| 差距 | 谁做了 | 建议 |
|---|---|---|
| **衰减/遗忘** | autograph（Ebbinghaus 降级）、mneme（压缩陈旧）、dream-skill（标 stale） | 给 `verified` 加「超期未复验 → 降权/标 stale」，不删文件，只在 `stats` 与检索排序里体现 |
| **语义矛盾检测** | mneme（冻结等裁决）、anda-brain（时间线）、hermes-dreaming（`conflicts`） | `dream` 现在只比数值。可加：同一实体的两个不同结论（如「默认用 A 库」vs「已换 B 库」）并列成 `conflict` 提案，人工裁决 |
| **wake gate** | hermes-dreaming（`wakeAgent: false`） | 我们靠 prompt 里的 `[SILENT]` 判断，等于每次都要唤醒模型。可加脚本级预检：无新会话/无过期/无断链 → 直接不唤醒 |
| **loss guard** | hermes-dreaming | 加一条：一次 apply 后若某目录篇数骤降 >X%，报告点名；防止误删 |
| **效果评测** | opendreams（15 任务 +4pp）、hermes-somnia（bench） | 我们只有 FAIL 计数。可做一个 10 题固定集（「上次那个部署脚本放哪了」这类），跑 apply 前后命中率 |
| **显式快照** | agentdream（backup+restore）、dream-skill（shasum） | 现在靠 git。可在 `dream-apply` 前自动打 `dream-output/.pre-apply/<run>.tar` 或记录 sha 清单 |

## 5. 结论

- **方向是对的**：Anthropic 官方 Dreams 的「输入不可变 + 输出新 store + 支持 instructions」与我们「提案只写 dream-output、apply 才落 L1」同构；agentdream 的 `accept/--only/--types/--min-confidence` 说明「分级应用」是行业共识。
- **我们比多数开源项目保守**：不让模型写正文、不做实体自动合并、不做自动衰减 —— 代价是覆盖面窄（只补断链/索引），收益是不会污染知识库。
- **最该补的两件**：① 语义矛盾检测（现在完全空白）；② 衰减（`verified` 超期只是被 lint 报告，不影响任何行为）。
- **不建议抄的**：全文 store 重写（agentdream/opendreams 风格）。我们的库是人工维护的 Obsidian，重写会覆盖人的排版与措辞；提取式增量更合适。

## 6. 待办（**未实现**，2026-12-08 排期）

按优先级，两项都还没写代码：

1. **语义矛盾检测**（最高优先）。现状 `dream` 只比数值，不做「同一实体的两个结论冲突」。
   设计：代码先按同名/别名聚类，模型只回答「是否矛盾 / 哪条更新」；产出 `conflict` 提案
   （两条原文 + 行号 + date/verified），**不自动修复**，人工裁决后写「新值 + `## History` 旧值」。
   参照 mneme（冻结裁决）、anda-brain（时间线）、autograph（in-place + History）。
2. **衰减**。现状 `verified` 超期只被 lint 报告，不影响行为。
   设计：**绝不删文件**；衰减只体现在 `stats` 展示、提案优先级、`boot` 输出里的过期提示；
   按现有 30/90/180 天分级。参照 autograph 的 Ebbinghaus、dream-skill 的 `stale` 标记。
   注意 qmd 没有 freshness 降权能力，不要改它的检索。

**明确不抄**：整库重写（会覆盖人工排版）、自动淘汰（只可借鉴「仅淘汰自己写过的条目」这条边界）。

待办原文记在 vault 的 `agent-memory/facts/dream能力边界与待办.md`（`## 待办 3 & 4`）。

## 7. 检索命令（可复现）

```bash
curl -x http://127.0.0.1:7890 -s "https://api.github.com/search/repositories?q=agent+memory+consolidation&sort=stars&per_page=10"
curl -x http://127.0.0.1:7890 -s "https://api.github.com/search/repositories?q=llm+agent+dream+memory&sort=stars&per_page=10"
```

检索时间：2026-12-08。上文 star 数与 pushed 日期均为当时值。
