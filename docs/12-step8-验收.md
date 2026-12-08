# Step 8 验收报告：verify（C 方案 · 状态实测）

> 本文中的人名、硬件、路径、用户名、端口、仓库名及运行数据均为示例或脱敏内容。

日期：2026-12-08 ｜ 复跑：`cd tests/step8 && ./rebuild.sh && ./run-step8.sh`

> **verify 不是 dream 的扩展，是独立子系统。** 三题拍板的结论：
>
> | 问题 | 结论 | 理由 |
> |---|---|---|
> | C 类结论放哪 | 单独 `runtime-<date>.md` | 实测有效期分钟级，塞进按时间排的 manifest 会让「昨天的提案」和「刚刚的实测」混在一起，apply 永远追不上 |
> | 通过时刷 `verified` 吗 | **不刷** | `verified` = 「这篇 fact 的结论被重新确认过」。实测只证明「5 条声明里的 1 条今天对」，刷日期是为整篇背书 = 伪造保鲜 |
> | 命令什么时候跑 | 独立 `amk.py verify` | dream 的痕迹只在 state.db（只读）。让它执行命令，攻击面就从「读数据库」扩到「跑 shell」 |
>
> 连带结论：**C 类结果不能 apply**（「路径不存在」不是改个值就能修的），`verify` 可以跑得比
> dream 勤（轻量、可每天跑），`dream-status` 只显示最新 runtime 摘要、不进 pending/applied 计数。

## 1. fixture 设计

`tests/step8/rebuild.sh` 生成 4 篇 fact + 4 个真实探针目标（真目录、真配置文件、假路径），
`run-step8.sh` 先起一个真监听（`python -m http.server 18777`）再跑 verify —— 端口判定必须打在
真 socket 上，不能 mock。

| # | 文件 | 声明 | 探针 | 期望 |
|---|---|---|---|---|
| 1 | `test-path.md` | `` `{B}/real/tool.txt` 是入口 `` | `Path.exists()` → 文件在 | passed |
| 2 | `test-path.md` | `` `{B}/gone/tool.txt` 还没删 `` | 不存在 | mismatch |
| 3 | `test-path.md` | `` `{B}/stale-tool` 已被删除 `` | 目录还在（否定的否定） | mismatch |
| 4 | `test-path.md` | `` `/usr/local/bin/mihomo` `` | Windows 主机 | skipped（跨平台） |
| 5 | `test-cmd.md` | `` `git` 命令可用 `` | `shutil.which` → 在 PATH | passed |
| 6 | `test-cmd.md` | `` `no-such-cmd-abc` 命令可用 `` | 不在 PATH | mismatch |
| 7 | `test-port.md` | `` `demo-http` 端口 18777 正在监听 `` | `netstat -ano` → LISTENING | passed |
| 8 | `test-port.md` | `` `fake-svc` 端口 18778 正在监听 `` | 无监听 | no_listen |
| 9 | `test-config.md` | `app.yaml` 的 `` `allow-lan` 为 false `` | 文件里 `allow-lan: false` | passed |
| 10 | `test-config.md` | `app.yaml` 的 `` `log-level` 为 debug `` | 文件里是 `info` | mismatch |

四条覆盖：**通过 / 不一致 / 未监听 / 跳过**四类结果各至少一条；「声称已删除但还在」单列，
因为它是 detect 假数据的关键 —— 只测 happy path 的判定器永远发现不了自己认错方向。

## 2. 实际结果

```
✔ runtime 报告已写入 tests/step8/out/runtime-2026-12-08.md
  通过 4 · 不一致 4 · 端口未监听 1 · 跳过 1（4 篇 / 10 条声明）

════════ 2. 断言：四类声明各按预期落位 ════════
  ✔ 通过: 期望 4 / 实际 4
  ✔ 不一致: 期望 4 / 实际 4
  ✔ 端口未监听: 期望 1 / 实际 1
  ✔ 跳过: 期望 1 / 实际 1
  ✔ [不一致] 含 'gone/tool.txt'
  ✔ [不一致] 含 'stale-tool'          ← 声称已删除但实际还在
  ✔ [不一致] 含 'no-such-cmd-abc'
  ✔ [不一致] 含 'log-level'
  ✔ [没有监听] 含 '18778'
  ✔ [跳过] 含 '/usr/local/bin/mihomo'
  ✔ [通过] 含 'real/tool.txt'
  ✔ [通过] 含 '18777'
  ✔ [通过] 含 'allow-lan'
  ✔ [通过] 含 'git'
  ✔ 全部断言通过
```

断言是**分区**核对（按 `## ` 切块后在各块内找），不是「报告里出现过这个词」——
后者会让归错类的条目照样通过。

### 只读与不可 apply

```
════════ 3. 只读校验：verify 不得改 vault ════════
  ✔ git status 干净：verify 没有改动 vault 任何文件（因此也没刷新 verified）

════════ 4. 报告不进 manifest：apply 看不到它 ════════
  ✔ 只有 runtime-*.md，没有 manifest.json / proposal.md

════════ 5. dream-status 顺带显示最新 runtime 摘要 ════════
还没有任何 dream 提案

🩺 最新 runtime 报告：runtime-2026-12-08.md（2026-12-08 07:18:45）
   ✅ 通过 **4** · ❌ 不一致 **4** · ⚠ 端口未监听 **1** · ⏭ 跳过 **1**
   实测不进 apply，只作参考
```

## 3. 真库首次实测（这是 verify 第一次真的有用）

```
扫描: 30 篇 / 可实测声明 55 条
结果: ✅ 通过 28 · ❌ 不一致 2 · ⚠ 端口未监听 0 · ⏭ 跳过 25
```

两条不一致都人工核实过：

| id | 声明 | 实测 | 核实结论 |
|---|---|---|---|
| r045 | `<APP_DIR>\启动代理.bat` 自启 | 不存在 | **真失效**。`ls <APP_DIR>` 里没有该 bat（目录现为 FlClash 本体 + `mihomo_run/`），笔记里的自启路径已过期 |
| r048 | `<HOME_DIR>\Downloads\<INSTALLER>.zip` 安装包 | 不存在 | **真失效**。Downloads 里已无该 zip（安装/解压后删了），笔记保留的是历史位置 |

25 条跳过里 22 条是 `/usr/local/bin`、`/etc/systemd/system`、`/root/...` 这类 **Linux 云主机路径**
（volumio 音乐库那篇全是），本机是 Windows → 一律 skipped 并注明原因，不判不存在。剩下 3 条是
`C:/...`、`hosts_<时间>.bak` 这类占位符。

另有一条值得单独提：`agent-memory-inject插件.md` 里抽出 `<VAULT>\agent-memory` ——
笔记正文里真的存了一个 `\x07`（BEL）控制字符，是写 `\agent-memory` 时 `\a` 被当转义吃了。
verify 把它标 skipped（含 shell 元字符），但那是**笔记本身的编码 bug**。

### 首测后的修正（人审产出）

首测报告的 2 条不一致人工核实后都修了，同时暴露了 verify 的两个特性：

| 动作 | 结果 |
|---|---|
| 删 `网络代理配置.md` 的「## 开机自启」整节 | 那段 bat 是 FlClash 原生方案之前的老方案（先起 mihomo、再起 UI、最后强杀 FlClashCore），与「当前架构」自相矛盾；bat 和启动文件夹副本实测均不存在 |
| 删 `references/代理工具配置.md` 的同名表格行 | 同一失效事实的第二处引用 —— **verify 只扫 facts/procedures，这处是 grep 才发现的** |
| 修 `agent-memory-inject插件.md` 的 BEL 字符 | 全库扫描确认只此 1 处；修后该条从 skipped 变 passed |
| 自己文档里的引用也改掉 | `dream能力边界与待办.md` 引用被测路径会**自指**成噪声，改成不带具体路径的写法 |

修正后重跑：`通过 29 · 不一致 1 · 跳过 25（30 篇 / 55 条）`。

剩下的 1 条是历史小节的安装包 zip（「2026-11-02 晚」事件记录）。它记的是当时发生了什么，
包删了不影响结论 —— **这是 verify 的已知噪声源：它没有「历史小节」的概念**。
不要为此放宽判据（放宽会漏掉埋在历史段落里的当前事实），靠人审挡。

## 4. 本轮修掉的 5 个真 bug（每个都是真库里撞出来的）

| bug | 症状 | 修法 |
|---|---|---|
| 中文否定词匹配不到 | 「已被删除」里没有连续子串「已删除」（中间夹「被」）→ 否定声明被判成肯定 | `已(?:经)?(?:被)?(?:删除\|卸载\|移除\|失效\|清理\|废弃)` |
| 行级否定误伤 | 「`agent-memory-kit`（校正，原记 `~/projects/` **不存在**）」→ 整行判否，把存在的东西报成「声称已移除」 | 否定只在 token 前后 10/25 字符内找 |
| 命令取首词 | `SELECT ... FROM` / `npm install -g` / `Loading plugin` 全被当命令名，25 条不一致里 22 条是这种 | 只认「`整串是一个命令名` + 声明式措辞」（`_CMD_DECL`），整 token 必须匹配命令名字符集 |
| `IP:PORT` 的 IP 段当端口 | `127.0.0.1:<PORT>` 抽出端口 127（`extract_claims` 没剥 IP 主体，只有 dream 的证据扫描剥了） | `extract_claims` 匹配前先 `strip_ipliteral()` |
| 盘符未挂载 ≠ 路径被删 | `E:\xw\UsbEAm...` 在 E 盘不存在时报「路径不存在」 | 盘符根不存在 → skipped「外接盘未挂载」 |

另外两处降噪（不是 bug，是判据）：`无 LISTENING（没跑）` 这类排障记录不当「在跑」的声明；
`C:/...`、`<时间>` 这类占位符路径直接跳过。

## 5. 安全边界（不可破的四条）

1. **白名单写死在代码里**：`probe_path` / `probe_command` / `probe_port_listen` /
   `probe_config_value` 四个函数，note 正文只提供**参数**，永远不当命令字符串执行。
2. **参数过白名单**：端口必须 `int` 且 1–65535；命令名过 `^[A-Za-z0-9._\\/:\-]+$` 且不含路径分隔符；
   路径过 `_SAFE_PATH_RE`（禁 `` ` " ' | & ; < > $ `` 和控制字符）。
3. **argv 列表 + `shell=False`**，永不拼 shell 字符串。
4. **超时 + 截断**：单条命令 5s 超时、输出 512 KiB 上限 —— 一条 `netstat` 挂住不能拖死整个 verify。
5. **写路径唯一**：报告走 `dream_safe_write()`，同样过「目录段 == `agent-memory` 就拒绝」的守卫。
   保住「整个工具只有一条写路径」这条规则 —— 一旦开了「verify 自己写文件」的例外，
   以后加功能第一反应就是再破个例。

## 5.5 第二批（首测之后补的两处漏报）

### ① 同路径多处引用只报一次 → 现在标注副本

实测触发：`<APP_DIR>\启动代理.bat` 在一篇 560 行的笔记里出现 **2 次**（正文 132 行 + 296 行）。
`seen` 按 `(kind, arg)` 去重后只报首次那行 —— 人工按报告改完第一处，第二处还是失效的。
这是**漏报**，比误报危险（误报有人审挡，漏报只给虚假安全感）。

修法：`add()` 遇到已存在的 key 时把行号记进 `also`，报告渲染成
「正文第 132 行（另有 1 处引用：第 296 行）」，表格行号列显示 `132 +1`。
仍只探测一次（端口/netstat 不重复跑），但每一处都可见。

fixture：`test-path.md` 里让 `gone/tool.txt` 出现两次，断言报告含「另有 1 处引用」和「第 6 行」。

### ② 只扫 facts/procedures → 默认加扫 references/

实测触发：`references/代理工具配置.md` 里有一张「开机自启 | `启动代理.bat`」的表格，与
`facts/网络代理配置.md` 是**同一条失效事实的两处副本**。verify 当时不扫这个目录，是我用
`grep -rn` 手工找出来的。

改：`--dirs` 参数，默认 `facts,procedures,references`；`references/` 在 vault 根，扫描时
先试 `agent-memory/<dir>` 再试 `<vault>/<dir>`。
**`archive/` 与 `reports/` 永不扫** —— 那里的失效路径是「当时是那样」，判它没意义。

先试跑一遍看噪声：`references/` 11 篇 → 31 条声明，28 通过 / 3 不一致，
3 条全部是 `工具路径速查.md` 里真实消失的目录（`低空便民`、`智慧生活`、`Vault\硬件`），
**零噪声**，于是转正。

### 第二批后的真库数字

```
扫描: 41 篇 / 可实测声明 86 条
结果: ✅ 通过 60 · ❌ 不一致 1 · ⚠ 端口未监听 0 · ⏭ 跳过 25
```

唯一剩下的是历史小节的安装包 zip（已知噪声源）。新发现并已修：3 处目录失效。

## 6. 能力边界（和「Step 8 通过」一起读）

| 判得了 | 判不了 |
|---|---|
| 反引号里的**具体**绝对路径是否存在（本机平台） | 散文里的路径、跨平台路径（只 skipped 不判定） |
| 「`x` 命令可用/在 PATH」的声明 | 命令在别的机器上、或只有 PowerShell cmdlet（`Test-Path`） |
| 同一行有「本机/监听/在跑」线索的端口 | 表格里无修饰词的裸端口行、对端端口（443/22） |
| 「配置文件 + 键 + 值」三元组同行的配置值 | 键值分离在两张表里的配置事实 |

55 条可实测 / 30 篇，覆盖率仍然有限 —— 但和 dream 互补：dream 管「历史会话里有没有对立值」，
verify 管「此刻本机是不是这样」。两者都不产 apply 权限给 C 类结论。
