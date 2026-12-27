# Hermes cron 提示词模板（5 个维护任务）

每个任务只干一件事，权限尽量单向（只读或只写）。**双向权限的任务最容易搞坏记忆库。**

注册方式：

```bash
hermes cron add --name "记忆同步" --cron "15 */2 * * *" --prompt "<见下>"
```

或者用 `cronjob_manage` 工具，`action=create`。

---

## 任务 A · 会话同步（只写）

频率：`15 */2 * * *`

```markdown
任务：把最近有价值的对话整理成记忆摘要

限制：
- 只使用 session_search、read_file、search_files、write_file
- 只允许新建文件，不要移动、删除、重命名任何已有文件
- 不要修改 memory/facts/、memory/user-profiles/、kernel/ 下的内容

## 🚫 保护白名单（绝对不能移动/删除）
- kernel/  memory/  archive/  skills/  index.md  changelog.md

步骤：
1. 浏览最近的对话会话
2. 跳过：简短问候、纯测试、没有结论的对话
3. 为每个有价值的会话写一份摘要到 memory/session-notes/YYYY-MM-DD-主题.md
   只记录：做了什么、为什么这么决定、留下了什么坑
   不要复制完整对话，不要写"用户问…我回答…"的流水账
4. 如果这次对话产生了新的"事实级"结论（不是过程），
   追加到 memory/facts/ 对应文件，没有对应文件就新建
5. 报告：处理了 N 个会话，写入 M 个文件
```

---

## 任务 B · 记忆体检（只读）

频率：`5 3 * * *`

```markdown
任务：记忆库体检，只报告不修改

限制：
- execute_code 不可用，用 terminal 代替
- 只使用 terminal、read_file、search_files
- 不要修改任何文件

步骤：
1. cd 到 agent-memory-kit 目录，运行：
   python scripts/amk.py lint --vault "<VAULT>"
   python scripts/amk.py stats --vault "<VAULT>"
2. 从 lint 输出里提取：错误数、警告数、L0 占用率
3. 如果占用率 > 85%，在报告里明确写"建议执行 amk.py promote"
4. 抽查索引：如果 vault 下有 .smart-env/multi/，抽一个 .ajson 检查 vec 是否为空
5. 报告 <300 字符：错误数 / 警告数 / L0 占用率 / 需要人工处理的事项
6. 报告写入 archive/reports/lint-YYYY-MM-DD.md，只保留最近 8 份
```

---

## 任务 C · 整理去重（读写，必须带白名单）

频率：`40 23 * * *`

```markdown
任务：合并高相似度文件、补全缺失标签

限制：
- execute_code 不可用，用 terminal
- 只使用 terminal、read_file、search_files、write_file

## 🚫 保护白名单（绝对不能移动/删除/重命名）
- kernel/           L0 内核
- memory/           记忆本体
- archive/          归档
- scripts/          脚本
- skills/           skill 目录
- index.md          主索引
- changelog.md      变更日志

## 允许的操作
1. 只处理 memory/ 之外的普通笔记目录
2. 文件相似度 > 80% 的文件对：合并到更完整的一份，删掉另一份
3. 对没有 tags 字段的文件补标签（不要动已有标签）
4. 合并后必须全文搜索旧文件名，更新所有 wikilink 引用

## 报告
写入 archive/reports/整理报告_YYYY-MM-DD.md，内容包括：
扫描文件数、发现的高相似对、合并了几对、删了几个、标签补充数
```

> ⚠️ 真实事故：整理任务把 `agent-memory/` 当成"待分类笔记"全部移进 `wiki/entities/`，
> 系统文档看起来完好，实际记忆已经读不到了。白名单是唯一可靠的防御。

---

## 任务 D · 占用率监控（只读）

频率：`0 9 * * *`

```markdown
任务：检查 L0 占用率并给出建议

限制：
- memory 工具在 cron 中不可用，不要调用
- 只使用 terminal、read_file
- 不要修改任何文件

步骤：
1. 从日志读占用率：
   grep "Memory at" ~/AppData/Local/hermes/logs/agent.log | tail -3
   提取 X/Y 格式的数字，算百分比
2. 如果日志里没有，直接算文件大小：
   read_file ~/AppData/Local/hermes/memories/MEMORY.md 与 USER.md，
   统计正文字符数（不含 frontmatter），上限 2200
3. 输出 <200 字符：
   - 占用率
   - <80% → "记忆占用正常"
   - 80-90% → "偏高，本周内建议执行 amk.py promote"
   - >90% → "紧急：下次交互式会话优先执行 amk.py promote"
4. 不要尝试自己执行迁移（无人监督环境下改记忆风险太高）
```

---

## 任务 E · dreaming 提案（只写提案，绝不 apply）

频率：`0 4 * * 1`（每周一 04:00；避开其它任务的时间点）

实测耗时：`dream` 0.4s · `verify` 0.4s（真库 86 条声明）· `dream-semantic` 23s（11 次模型调用）。

```markdown
任务：为本地记忆系统生成 dreaming 提案（产物只进 dream-output/，绝不 apply、绝不改 L1）。

工作目录 $KIT；知识库 $VAULT。

### 1. 实体纠错提案（dream）
timeout 600 python scripts/amk.py dream --vault "$VAULT" --lookback 30d 2>&1 | tail -20
- 默认已排除最近 24h 会话与 cron/subagent 来源，不要加 --all。
- 非 0 退出时记下错误尾部，继续下一步。

### 2. 本机状态实测（verify）
timeout 900 python scripts/amk.py verify --vault "$VAULT" 2>&1 | tail -15
- 逐条实测笔记里的路径/命令/端口/配置声明，单条 5s 超时。

### 3. 语义层提案（dream-semantic）
timeout 600 python scripts/amk.py dream-semantic --vault "$VAULT" --task both \
  --allow-create --min-create-hits 3 --min-hits 3 --max-targets 10 --max-wiki-files 45 2>&1 | tail -20
- 依赖本地 OpenAI 兼容网关。连不上就写「网关未启动，语义层跳过」，不要反复重试。

### 3b. 语义矛盾检测（dream-conflicts）
timeout 300 python scripts/amk.py dream-conflicts --vault "$VAULT" --model deepseek-flash 2>&1 | tail -8
- 只出 frozen 提案（不产 proposed_edit，dream-apply 不会动）；有 conflict 就在最终回复里报「冲突 N 条（待裁决）」。

### 4. 汇总（用 python 读 manifest.json 统计，不要凭输出里的话自己数）
- ls -1t "$DREAM_OUT" | head -5，找出今天日期开头的 run 目录
- 对每个 manifest.json：统计 items 的 action/verdict 分布（conflicts 用 action=conflict/keep）

### 禁止
- 不执行 dream-apply，不写、不删、不移动任何 L1 文件，不 git commit，不跑 qmd update/embed。

### 最终回复（<400 字符）
- 每套一行：`dream: N 条提案`、`verify: N 条与实测不符`、`dream-semantic: edit X · create Y · keep Z`、`dream-conflicts: 冲突 N 条（待裁决）`
- 有提案时附待审目录与命令：`amk.py dream-apply <run-dir> --yes`
- 某步失败写「X 失败：<一行原因>」，不要假装成功
- 四套全零提案且无失败 → 只回 `[SILENT]`（Hermes 的静默控制符，不推送）
```

**为什么和任务 B（记忆体检）分开**：体检只读 `agent-memory/` 的 frontmatter 与断链，是「结构完整性」；
dreaming 走的是三种证据（历史会话 / 本机实测 / 语义互链），产物必须人工过一遍才能入 L1。
合在一起会让「只读体检」拿到写权限，也会让「提案」被当成「结论」。

---

## 为什么定时任务不该自己迁移记忆

它在无人监督下运行，一旦判断失误（比如把"不要把密码写进记忆"这条安全约束下沉了），
代价是之后所有会话都少了这条保护，而且没人会发现。

**分工**：机器负责提醒，人（或交互式会话）负责决策。
