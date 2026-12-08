# Step 9 验收报告：dream-semantic（语义层 dreaming）

> 本文中的人名、硬件、路径、用户名、端口、仓库名及运行数据均为示例或脱敏内容。

> 对应 Anthropic《The components of agent memory》里 dreaming 的后两种用法：
> **(5) 补缺口**（把指向缺失页的链接改指已有页，或补建页面）与 **(2) 建记忆表示**（为目录生成 wiki 索引）。
> 前两种（纠错、数值对决）已由 Step 7 的 `amk.py dream` 覆盖，状态实测由 Step 8 的 `amk.py verify` 覆盖。

## 0. 一句话结论

`amk.py dream-semantic` 把「断链该指哪、缺页要不要建、目录长什么样」变成**可审的提案**：
候选由代码算、模型只做判断题、正文由代码从库里摘原文。真库首跑补了 9 个落点页 + 1 个目录索引，
全库断链引用 256 → 225 处，**零幻觉写入**（正文 100% 是库内原文摘录）。

## 1. 三者的分工（不合并的理由）

| | `dream` | `verify` | `dream-semantic` |
|---|---|---|---|
| 证据 | 历史会话（state.db，只读离线） | 此刻本机（netstat / which / exists） | 笔记互链结构 + 库内正文 |
| 判什么 | 端口/版本有无对立值 | 路径/命令/端口/配置现成不成立 | 断链归属、缺页、目录索引 |
| 用模型 | 否 | 否 | 是（OpenAI 兼容网关，默认本地 FreeLLMAPI） |
| 产物 | manifest（可 apply） | runtime 报告（不可 apply） | manifest（可 apply） |

`dream` 的攻击面只有「读数据库」，`verify` 是「跑白名单探针」；`dream-semantic` 多了一个**不可信输出源
（模型）**，所以它的安全设计围绕「模型的答案不可全信」展开，而不是围绕 shell 安全。

## 2. 两个任务

### A. `--task gap`：断链补缺口

1. 扫全库 `[[链接]]`（跳过代码围栏、图片、`archive/reports/对话记录` 等 skip 目录），
   按引用次数降序取 `--max-targets` 个目标
2. 每个目标算候选：归一化（全半角/大小写/空白/标点）+ 相似度 + 包含关系，阈值 0.7，
   **去掉数字再比一次**（否则 `2026-06-20 Codex 对话汇总` 会靠日期撞上 `2026-06-30`）
3. 候选 + 引用上下文喂给模型，只允许回答 `link / create / keep` + 置信度
4. 落回代码：
   - `link`：候选必须能解析回清单里的真实文件（`sem_resolve_choice`），且 `sem_linkable()` 通过
     —— **只做归一化同名**（`AI编程` → `AI 编程`）
   - `create`：目标名不含「索引/汇总」、路径不存在、库内提到它的原文 ≥2 处、
     `--min-create-hits` 引用次数达标
   - 其余：`keep`，在 proposal 里列出来供人扫一眼

### B. `--task wiki`：目录索引（记忆表示）

给目录内每篇笔记的路径 + 首段生成 `{"intro","groups":[{"name","items":[{"path","desc"}]}]}`，
代码校验每个 path 必须真实存在（模型编的 `wiki/concepts/幻觉页.md` 会被丢掉），
渲染成 `<dir>/_index.md`（覆盖模式带 sha256 校验）。

## 3. 安全边界（写进代码，不写进提示词）

1. **候选由代码给，答案必须落回候选**：模型给的 target 支持序号/路径/stem，
   解析不到就降级 keep —— 实测模型会返回不存在的候选名（fixture `[[幻觉目标]]` 专测这条）。
2. **改链只做归一化同名**：见 §5 的两条误判。同名之外的缺口交给落点页，不做语义猜测。
3. **新页默认「提取式」**：正文由 `sem_collect_mentions()` 从库内抽原句（跳过 changelog/log/index、
   跳过「> 关联：[[a]] | [[b]]」导航行、跳过只有自链的短残行、同句去重），模型不写正文。
4. **`--llm-page` 有 5 道内容校验**：frontmatter 非空且有 tags/date、tags 全英文小写、
   正文有 H1、所有 `[[链接]]` 指向库内真实笔记、不自链接；不过就带错误提示重试一次，仍不过则 keep。
5. **写盘唯一通道**：所有产物走 `dream_safe_write()`（目标路径含名为 `agent-memory` 的目录段就拒绝），
   只有 `dream-apply --yes` 能写 L1，且先全校验 sha256（任一不匹配整体拒绝），
   `create_file` 目标已存在时必须带 overwrite + sha。

## 4. fixture 验收（`tests/step9`，离线假网关，可重复）

```
$ cd tests/step9 && ./rebuild.sh && ./run-step9.sh
════════ 1. dry-run 不落盘 ════════
  PASS  dry-run 未创建输出目录
════════ 2. 正式跑（gap + wiki） ════════
  Phase 1 Index: 8 篇笔记 · 网关 http://127.0.0.1:18099/v1 · 模型 fake
  Phase 2 Gap: 断链目标 7 个，本次处理 7 个（min_hits=1）
    [1/7] + 新建 wiki/concepts/Docker.md（源 3 处引用）
    [3/7] + 新建 wiki/concepts/虚拟化技术.md（源 3 处引用）
    [4/7] [[AI编程]] → [[AI 编程]] (0.90) 1 处
  Phase 4 Wiki: wiki/concepts/_index.md（4/5 篇）
  ✔ 提案已写入 .../out/2026-12-08-...
    edit 1 · create 3 · keep 4 · error 0 · 调用 8 次
== gap：改链（只做归一化同名） ==
  PASS  [[Docker]] 与 [[Docker实践]] 不同名 → 不许改链
  PASS  归一化同名 [[AI编程]] → [[AI 编程]]
  PASS  每条 edit 带 sha
  PASS  edit 置信度只有 high/medium
== gap：防幻觉 / 阈值 / 代码块 ==
  PASS  代码围栏里的 [[示例链接]] 未被当成断链
  PASS  模型幻觉候选没能进 proposed_edit
  PASS  [[幻觉目标]] 被降级为 keep
  PASS  名称中间重合（Codex）不许改链 → keep
  PASS  置信度 0.4 < 0.75 → keep
== gap：新建页（提取式） ==
  PASS  [[Docker]] 无同名页 → 建提取式落点页
  PASS  引用 3 次的 [[虚拟化技术]] 产出新建提案
  PASS  路径合法：wiki/concepts/虚拟化技术.md
  PASS  带 frontmatter + auto-stub 标记
  PASS  正文是「库内出现」摘录，不是模型作文
  PASS  摘录来自 ≥2 篇笔记
  PASS  提取式页面置信度 high（无模型幻觉风险）
== wiki 索引 ==
  PASS  生成一份目录索引提案
  PASS  索引落在 <dir>/_index.md
  PASS  模型编造的 wiki/concepts/幻觉页.md 被过滤
  PASS  覆盖 5 篇（≥5）
  PASS  索引带 frontmatter + 生成标记
== 写盘边界 ==
  PASS  create 路径全是 vault 内相对路径
════════ 2b. --llm-page 路径：短内容必须被拒 ════════
  PASS  --llm-page 生成的短页被校验拒绝并 keep
════════ 3. apply dry-run ════════
  PASS  dry-run 未改动源文件
  PASS  dry-run 未创建新文件
════════ 4. apply --yes ════════
  PASS  [[Docker]] 保持原样（不同名不改链）
  PASS  没有硬改成 Docker实践
  PASS  [[AI编程]] 已改写为 [[AI 编程]]
  PASS  代码块里的示例链接保持原样
  PASS  新建页存在且是提取式（≥2 条库内原文摘录）
  PASS  索引页已落盘
  PASS  索引含真实页、不含幻觉页
  PASS  已应用条目不再 pending
════════ 5. 旧 manifest 再 apply → 必须整体拒绝 ════════
  PASS  二次 apply 退出码 1（拒绝）
✔ Step 9 全部通过
```

假网关同时扮演「会幻觉的模型」：对 `[[幻觉目标]]` 故意返回不存在的候选、对 wiki 索引故意多给一个
不存在的 path —— 两条都必须被代码挡掉，而不只是被提示词劝住。

## 5. 真库首跑与质量迭代（2026-12-08）

### 5.1 首跑：模型写的正文不可用

```
python scripts/amk.py dream-semantic --vault "$HOME/Obsidian Vault" --task both \
  --allow-create --min-create-hits 3 --min-hits 3 --max-targets 8
→ edit 1 · create 7 · keep 1 · 调用 15 次
```

7 个新建页全部**格式合规、事实胡编**：

| 页面 | 编造内容 |
|---|---|
| `Cursor.md` | 「内置 `frontmatter修复工具` 可在文件保存时自动校验 YAML」 |
| `Workflow.md` | 「`agent-desktop` 提供可视化编排界面，允许用户拖拽节点构建流程」 |
| `Docker.md` / `深度学习.md` | frontmatter 是空的 `---\n---` |
| `Workflow.md` | tags 写成 `[Workflow, AI Agent, ...]`（大写 + 空格） |

根因不是提示词不够狠，而是**给模型的素材只有几行上下文、给的名字却是全库百余个 stem**，
它就从名字里随机拼句子。加校验（frontmatter/tags/H1/链接存在）后 create 降到 0 ——
说明「校验严」和「模型写得好」是两件事，不能靠收紧提示词解决。

### 5.2 改法：正文改成提取式

`sem_collect_mentions()` 从库内抽原句（带笔记名 + 行号），页面结构固定为
「一句话说明 + `## 库内出现` 列表 + `## 相关`」，模型只负责判断「该建哪页」。
`--llm-page` 保留模型整篇写的能力，但默认关闭。

提取式页面的第一版还有两类噪音，加了两条过滤：

| 噪音 | 例子 | 修法 |
|---|---|---|
| 流水/索引文件 | Docker 页摘到 changelog 的「删除 5 个容器回收 3.1GB」 | stem 在黑名单（changelog/log/index/_index/readme）就跳过 |
| 导航行 | HNSW 页摘到「`> 关联：[[a]] \| [[b]] \| [[HNSW]]`」 | 以 `>` 开头且含 ≥2 链接，或一行含 ≥3 链接 → 跳过 |
| 自链残行 | 「`- [[Docker]] - 容器技术`」 | 短于 25 字且链接全是目标自身 → 跳过（长句里的自链保留） |

### 5.3 改链：两次语义误判，收窄到「只做归一化同名」

| 误判 | 模型理由 | 为什么危险 |
|---|---|---|
| `[[2026-06-20 Codex 对话汇总]]` → `[[Codex]]` | 「候选为正确笔记，主题一致」 | Codex 是 CLI 参考页，会话汇总 ≠ 工具参考；类型不同 |
| `[[Docker]]` → `[[Docker实践]]` | 「同名主题」 | 概念页 ≠ 实践记录页；改完链接语义就歪了 |

先试过「前后缀 + 长度比」规则，仍放行「Codex 是 Codex 对话汇总 的前缀」这种所属关系。
最终收窄为 `sem_norm(target) == sem_norm(stem)` 才自动改链 —— 真库可自动改的只剩
`AI编程`→`AI 编程`、`obsidian`→`Obsidian` 这类纯写法差异，其余全部建落点页。
**改链是确定性操作用来做确定性的事；语义缺口用落点页反向解决**（落点页列出所有提到它的笔记，
比硬猜一个目标安全，而且信息量更大）。

### 5.4 最终数字

```
Phase 1 Index: 百余篇笔记 · 网关 http://127.0.0.1:<GATEWAY_PORT>/v1 · 模型 qwen-flash
Phase 2 Gap: 断链目标 29 个（min_hits=3），本次处理 14 个
Phase 4 Wiki: wiki/concepts/_index.md（33/35 篇）
→ edit 0 · create 10（9 落点页 + 1 索引）· keep 5 · error 0 · 调用 15 次 · 约 60s
```

apply 后：

```
改了 10 个文件：wiki/concepts/{Workflow,Docker,深度学习,CANN,Cursor,HNSW,IVF,MicroVM,MoE,_index}.md
```

全库断链：**两百余处 / 百余个目标 → 减少约 12%**（笔记篇数增加约 6%）。

落点页样例（`wiki/concepts/MicroVM.md`，正文全是原文）：

```markdown
# MicroVM

> 自动生成的概念落点页：汇总库内提到「MicroVM」的 2 处原文。正文全部摘自现有笔记、未做改写…

## 库内出现

- [[AI Agent沙箱原理 - CubeSandbox]]（第 36 行）——「3. **MicroVM**：精简版虚拟机，独立内核+快速启动，是云沙箱的主流方案」
- [[沙箱]]（第 96 行）——「1. **基于 MicroVM**：独立内核 + 快速启动」
```

## 6. 已知边界

| 判得了 | 判不了 |
|---|---|
| 归一化同名的断链（改链） | 不同类型页面的语义近似（Codex 案例）—— 一律 keep |
| 有 ≥2 处正文提及的缺失页（落点页） | 只出现在导航行里的概念（素材=0，keep） |
| 目录索引的分组与一句话描述 | 索引分组的「正确性」（模型归纳，人工扫一眼） |
| 代码块内的链接不误判 | MDX/HTML 注释里的链接（当前按普通行扫） |

代价与成本：百余篇全库一次约 60s / 15 次调用（qwen-flash 走本地 FreeLLMAPI，免费额度）；
`--max-calls` 硬预算 + `--max-targets` 限制本次处理量，可以按周增量跑。

## 7. 复盘：三条可复用的教训

1. **「格式合规」不等于「事实正确」**：校验器能挡空 frontmatter、大写 tag、自造链接，
   但挡不住「Cursor 内置 frontmatter 修复工具」这种读起来很顺的编造。**闸门要放在生成方式上**
   （提取式），而不是放在生成后的检查上。
2. **弱模型的判断只在「二选一 + 候选清单」里可信**：让它从 8 个候选里挑一个、或说 keep，
   可靠性够；让它自由写 800 字，可靠性为零。设计时把自由度收紧到判断。
3. **验收要能「证伪」**：假网关故意返回幻觉候选、不存在的 wiki 路径、短内容、低置信度，
   每条都要有一条断言 —— 只测 happy path 的 fixture 会在真库上全崩（本次第一版就是这样）。
