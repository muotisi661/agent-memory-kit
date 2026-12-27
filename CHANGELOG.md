# 变更日志

本项目遵循 [语义化版本](https://semver.org/lang/zh-CN/)，格式参考
[Keep a Changelog](https://keepachangelog.com/zh-CN/)。

## [Unreleased]

### 新增

- `amk.py gc`：按**文件名日期**回收过期流水（默认 `reports/` 里 >30 天的 `*.md`）→ 只 `move` 到
  `archive/reports/`，**没有任何删除路径**（不 unlink、不 git rm）；无日期文件原地不动并单独列清单；
  目标同名：内容一致跳过（不删源），不一致加时间后缀另存，绝不覆盖；默认 dry-run（有过期项退出码 1，
  `--apply` 才移动，复跑「过期 0」退出码 0）。离线回归 `tests/step17`（日期全用 `date.today()` 现算）。
- **volatility 保鲜分级（`stats` / `lint`）**：`stats --layout flat` 的 freshness 改为按 frontmatter
  `volatility: state|external|stable` 分档（30 / 90 / 180 天）判定超期，统计范围扩到
  `agent-memory/facts` + `procedures` + `references/` + `wiki/references/`；缺 volatility 按最保守的
  state 档算并单列 `缺 volatility`。输出形如「共 65 篇，超期 0（state 0/43 · external 0/14 · stable 0/8）
  · 缺 verified 0 · 缺 volatility 0」。`lint --layout flat` 对 facts / procedures 缺 volatility 报警告。
  回归 `tests/step16`（fixture 扩到 7 篇：三档超期 + 60 天 external 不算超期 + 缺 verified + 缺 volatility）。

## [0.1.3] - 2026-12-27

### 新增

- `amk.py dream-conflicts`（语义矛盾检测，待办 3 落地）：扫 `agent-memory/facts` / `procedures` 里
  的 `| 主语 | 值 |` 两列表格行与 `- **主语**：值` 字段行 → **同主语、不同值、不同文件** = 候选对
  （纯代码聚类；泛称主语 状态/类型/端口/版本… 与同一篇内部不配对）→ LLM 只回答
  `conflict / same / distinct` 与 `newer`（a|b|unknown）→ `conflict` 条目 `state=frozen`，
  **不产 proposed_edit / create_file**（`dream-apply` 只认这两种，不会动冲突）—— 等人工裁决。
  产物只写 `dream-output/`；离线回归 `tests/step14`（正例 / 同义 / distinct / 泛称过滤 / 同文件不配对）。
- `dream-status` 汇总新增「⚖ 待裁决冲突 N 条（frozen）」。
- `dream-apply --yes` 写盘前备份 + 新命令 `dream-restore`：备份写进 `<run>/backup/backup_index.json`
  与 `backup/files/<把 / 换成 __>.orig`（记 existed / sha256 / after_sha256）；`dream-restore <run>` 默认 dry-run，
  `--yes` 还原被覆盖文件（原字节）、删除新建文件；apply 之后又被改过的文件默认整批拒绝，`--force` 才覆盖。
  离线回归 `tests/step15`（backup 索引 / dry-run 不改 / 还原字节一致 / 冲突拒绝与 --force）。
- `amk.py stats --layout flat` 新增 freshness 一行：按 `verified` 距今统计 `>30` / `>90` / `>180` 天与缺
  `verified`（只统计 `agent-memory/facts` + `procedures`，跳过 README.md）。**纯展示**：不删文件、不改检索，
  文案写「过期=待复核不是事实错」。离线回归 `tests/step16`（按 `date.today()` 现算，不写死日期）。
- `dream-apply` 新增 `--types <edit,create|contradicted,stale>` 与 `--min-confidence low|medium|high`
  两个过滤器（与 `--only` 并列）；回归并入 `tests/step15` 第 5 节。
- `verify` 报告：每条「不一致」多一行「建议」；「端口未监听」表新增「建议」列（`_KIND_HINT` 按 kind 给处置方向）。

### 安全

- `dream-semantic` 发模型前脱敏：新增 `screen_secrets()`，`sem_llm_json` 送出 system/user 前把
  `sk-` / `rk-` / `ghp_` / `github_pat_` / `AKIA` / `AIza` / `nvapi-` / `freellmapi-` / `tp-` /
  `-----BEGIN ...-----` 形态的凭据字符串替换为 `[REDACTED]`。只改发出去的那份副本，磁盘笔记不动。
  `tests/step9` 加「脱敏探针」fixture 与断言（假网关记录收到的每个请求，断言 canary 不在里面）。

### 修复

- **`dream-semantic` wiki 索引丢弃全部分组（deepseek-flash 实测）**：`sem_render_wiki_index` 要求
  `path` 精确等于 `wiki/concepts/X.md`，模型实际常只回文件名（`X.md`）→ 48 篇 used=0，
  低于阈值整页被丢（`wiki 索引覆盖不足（0/48），丢弃`）。现在：缺目录前缀就补、缺 `.md` 就补，
  仍不中再按唯一 stem 兜底。另：wiki 分支 `max_tokens=2500` 对 reasoning 模型不够（思考把额度吃光、
  `finish_reason=length`、content 无 JSON），提到 8000（实测 9000 时 48 篇一次 stop）。
- **`dream-semantic` 落点页素材被污染**：`sem_collect_mentions` 把两类零信息行当成「库内原文摘录」——
  ① `## 🔗 相关页面` 下的 `- [[X]] - 一句话` 导航列表项（长度 27 > 25，旧「短残行」规则拦不住）；
  ② 讨论该不该建页的元讨论行（如「不为消死链批量建空壳页：X 这类概念标记是待写状态」）。
  真库实测建出的页，正文等于「按规范不要建这一页」，自相矛盾且零信息。现在：导航型小节整段跳过、
  元讨论行不收录、标题命中时改取该节第一句实质行（`## 5. 注意力机制（Attention）` 这类标题
  自身不含叙事，之前整节被跳过，只剩导航行可收）。
- 导航小节判据必须收紧到短标题：首版按「标题含导航词」判断，把 `## 3. 索引参数怎么调（最常踩的坑）`
  当成导航小节，整节吞掉 `HNSW 的 M 与 ef_construction` 真素材。

### 测试

- `tests/step9` 新增「素材陷阱」fixture（4 篇笔记、引用 3 次全落在导航行与元讨论行，唯一真素材是
  `## X（详解）` 节首句）+ 4 条断言。关掉两处过滤时断言全红并真的建出零信息页 —— 用例有效性已对照验证。
  坑：陷阱必须拆到**不同笔记**，同一篇里收到第一条就 `break`，第二条测不出来（首版就写在同一篇，假绿）。

### 其它

- `adapters/hermes/git-hooks/post-commit`：Windows（MINGW/MSYS/CYGWIN）上未设 `AMK_GIT_SSL_BACKEND` 时
  自动加 `-c http.sslBackend=openssl`；Linux/macOS 不动（不少 Linux git 只编译了 gnutls，硬带该后端会直接
  推送失败，Muse VM 实测）。
- `adapters/hermes/cron-prompts.md` 任务 E 补「3b dream-conflicts」段（只出 frozen 提案、待裁决），
  汇总与最终回复对齐四套流水线。

## [0.1.2] - 2026-12-14

### 修复

- `stamp --files` 传 `../` 或库外绝对路径时会直接改库外文件 → 现在过 `_inside_vault()`，越界即跳过并提示。

### 文档

- `docs/09` 坑编号连续化：原「坑 3.5」改为坑 4，其余顺延为 5/6/7（此前是 1/2/3/3.5/4/5/6 七段，
  与 README「7 个坑」的取数口径对不上）。

## [0.1.1] - 2026-12-14

### 修复

- **dream-apply 路径穿越**：提案里的 `path` / `target` 直接 `resolve()` 后 `os.replace`，
  没有包含性检查 —— 提案内容来自模型判断（`dream-semantic --llm-page` 让模型整篇写），
  一份被污染的 manifest 里的 `../` 能写到 vault 之外。新增 `_inside_vault()` 钉死路径，
  `tests/step7` 加三条断言。
- **写文件行尾不一致**：只有 `stamp` 保留原行尾，`dream-apply` 的编辑分支与 `refresh-index --write`
  在 Windows 上把 LF 写成 CRLF（改一个字段显示成全文 diff），而 `create_file` 又强制 LF。
  现在统一：编辑保留原行尾、新建写 LF。
- `tests/step13` 自身三处缺陷：第 11 节依赖 cwd、`pwd` 未取原生路径（git.exe 不认 `/d/...`）、
  中间输出落进仓库。
- **`archive --to` / `--file` 边界**：`--to ../../x` 会把笔记 `shutil.move` 到库外之后才崩在
  `relative_to()`；现在先校验（`--to` 只允许字母/数字/`.`/`_`/`-`，`--file` 必须在库内）。
- **`create_file` 覆盖已存在文件必须带 sha256**：原先 `overwrite: true` 但缺 `sha` 就放行，
  与 edit 分支的强制校验不一致。
- **部分应用不再静默**：`dream-apply --yes` 里若有条目因「目标行已不存在」被跳过，
  现在退出码 3 并提示重新跑 dream（原先 exit 0，脚本/agent 会当成全部应用）。
- `dream_safe_write` 写 manifest / proposal 统一 LF（Windows 上原先跟着平台变成 CRLF）。

### 其它

- `lint` 全库 `rglob` 从三次降到一次；删掉从未使用的 `n_ok` 变量；
  frontmatter 重复 key 检测的两份复制实现抽成 `dup_frontmatter_keys()`。
- 文档计数按实测校正：闸门 **8 道**（门 0-7）、`tests/step13` **13 个闸门用例（八拦五放）+ 4 项自动推送**、
  Obsidian 特有坑 **7 个**，且 docs/09 的编号改成连续的坑 1-7（此前是 1/2/3/3.5/4/5/6）。

### 新增

- **git 提交硬闸门** [`adapters/hermes/git-hooks/pre-commit`](adapters/hermes/git-hooks/pre-commit)：
  八道检查（`.dream-lock` / changelog / index / 批量 session-note / 新档案登记 / `verified` /
  凭据形态 / frontmatter 硬错误），路径与目录全部走环境变量，自带 `AMK_BYPASS=1` 应急出口。
- **post-commit 自动推送** [`adapters/hermes/git-hooks/post-commit`](adapters/hermes/git-hooks/post-commit)：
  变基/合并中间态不推、远端分叉时 `pull --rebase --autostash` 重试、rebase 失败回滚（本地提交绝不丢）、
  推送失败只警告。代理与 SSL 后端可选（`AMK_PROXY_PORT` / `AMK_GIT_SSL_BACKEND`）。
- **`AGENTS.md`**：clone 后必做三条（装 hook、`core.quotepath false`、验证真的在拦）、改动硬规则、
  闸门拒因对照表、dream 零产出怎么读、发版步骤。给 agent 读，与人读的 README 分工。
- `docs/05-maintenance.md`「把收尾规则变成硬闸门」：软约束为何静默失效、八道闸门清单、
  五个实施坑（`.git/hooks/` 不进版本控制、Windows `core.hooksPath` 必须原生路径、
  `core.quotepath=false` 否则中文笔记静默漏检等），以及「dream 零产出 ≠ 健康」。
- 第八条铁律 **硬闸门 > 软提示**。
- `tests/step13`：13 个闸门用例（八拦五放）+ 4 项自动推送用例，自带临时仓库与 bare 远端，不依赖外部状态。

### 文档

- README 补 **flat 布局**说明（此前只在 `--help` 里出现，而真实库大多是 flat）与「跑回归测试」。
- README 目录节补 `tests/`、`AGENTS.md`。
- `.gitignore` 显式忽略 `.dream-lock` 与 `tests/step13` 的临时仓库。

## [0.1.0] - 2026-12-14

首个公开版本：一套可落地的方法论文档 + 一个单文件、零第三方依赖的 CLI。

### 方法论（docs/01–10）

- **架构**：L0 内核（每次注入，≤2200 字符）/ L1 知识库 / L2 语义索引 / L3 归档 的四层模型，
  以及层间流动的四条触发规则。
- **写入协议**：什么该记、记到哪一层、怎么起名、frontmatter 怎么写；「三闸门」判定上升。
- **升降级**：L0 占用 >85% 时的下沉流程，含保护词白名单（含「必须 / 禁止 / 安全 / 删除」等
  保护词且不超过 200 字的条目绝不下沉）。
- **启动协议**：会话启动注入什么、什么时候才该向用户复述记忆、启动自检清单。
- **维护**：五个定时任务的抽象版（会话同步 / 整理 / 占用率监控 / 深度体检 / dreaming 提案），
  以及白名单保护目录。
- **反模式 16 条**：易腐值写死、索引「成功」但向量为空、同一件事存两份、状态写进记忆导致重做等。
- **接入与迁移**：Hermes desktop 适配、从零迁移、Obsidian 落地流程（含 7 个特有坑）。
- **Dead Ends（认知墓碑）**：记录「试过且失败」的路线，附参考补丁。

### CLI（`scripts/amk.py`，15 个子命令）

| 命令 | 作用 |
|---|---|
| `init` | 初始化四层结构 + 模板（幂等，不覆盖已有文件） |
| `lint` | 体检：frontmatter、标签、死链、空壳、空向量、L0 占用率；`--fix` 安全修 frontmatter |
| `fmcheck` | frontmatter 硬错误专项：重复 key、块未闭合、`tags` 非法；比 `lint` 更严，适合 CI |
| `boot` | 生成可直接注入的启动上下文包（L0 全文 + 索引清单，可带检索词） |
| `promote` | 把过长的 L0 条目下沉到 L1，替换成指针（支持 `--dry-run`） |
| `stats` | 各层文件数 / 字符数 / 占用率 / 最近更新 |
| `archive` | 一次性内容归档到 `archive/YYYY-MM/` |
| `audit-entities` | 实体抽取审计：每篇 fact 的实体 → `state.db` 命中的 top 会话 |
| `dream` | 离线纠错：历史会话里的对立值 → 提案（只写 `dream-output/`，不碰 L1） |
| `dream-apply` | 应用提案（默认 dry-run，校验 sha256，`--only` 可选条） |
| `dream-status` | 提案 pending/applied 状态 + 锁 + 最新 runtime 摘要 |
| `dream-semantic` | 语义层 dreaming：断链补缺口 + 目录 wiki 索引（模型只做判断，正文提取式） |
| `verify` | 状态实测：路径 / 命令 / 端口 / 配置此刻是否成立 → `runtime-<date>.md` |
| `stamp` | 把 `updated` / `updated_by` / `model` 写进 frontmatter（替换式，绝不追加） |
| `refresh-index` | 现算统计数字并刷新 `README.md` / `index.md` 的 AUTO 标记块 |

### 安全设计

- **写 L1 只有一条路径**：`dream-apply` 且必须 `--yes`，逐条 sha256 校验；`dream` / `verify` /
  `dream-semantic` 一律只读。
- **模型只做判断，不写正文**：`dream-semantic` 的新页正文是库内原文摘录；
  `--llm-page` 让模型整篇写时过五道校验（frontmatter 非空 / tags 全小写 / 有 H1 / 回链存在 / 不自链接）。
- **落点页不能自我增殖**：`auto-stub` 页不计入断链引用数，也不当摘录素材。
- **`verify` 的命令白名单写死在代码里**，笔记正文只提供参数，不执行笔记里的任何字符串。
- **`verify` 从不刷新 `verified`**：实测只证明单个值今天对。

### 测试

- `tests/step7`–`step12`：dream 端到端（提案只读 → 审核 → apply → 二次 apply 拒绝）、
  verify 只读性、语义层落点页、AUTO 统计块幂等、stamp 追加/替换/CRLF/空值修复、
  auto-stub 防增殖。全部 fixture 可 `rebuild.sh` 重建。

### 脱敏

发布版所有文档、示例 vault、fixture 与脚本默认值均使用占位符或虚构值；
真实用户名、盘符路径、本机端口与库规模不入库。`.gitignore` 默认拒绝凭据与私钥。

[0.1.2]: https://github.com/muotisi661/agent-memory-kit/releases/tag/v0.1.2
[0.1.1]: https://github.com/muotisi661/agent-memory-kit/releases/tag/v0.1.1
[0.1.0]: https://github.com/muotisi661/agent-memory-kit/releases/tag/v0.1.0
