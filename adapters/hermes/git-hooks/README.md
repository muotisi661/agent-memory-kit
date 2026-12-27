# git 硬闸门（pre-commit）

把「收尾文档」「verified」「frontmatter 合法」从提示词里的**软约束**变成提交时的**物理拦截**。

软约束为什么不够：规则写在 skill / SOUL 里，skill 没被加载、或用长会话压缩后淡出上下文，规则就静默失效 ——
而没人会去核对「这条提交是不是漏了 changelog」。挪到 git 上才叫强制（社区共识：hook 强于 prompt）。

## 八道闸门

| # | 拦截条件 | 触发场景 |
|---|---|---|
| 0 | 存在 `.dream-lock` | dream 正在写提案 —— 半成品一旦被 `git add -A` 收走就永久进入历史 |
| 1 | 改了记忆库笔记，但没同时暂存 `changelog.md` | 收尾文档缺失 |
| 2 | 改了记忆库笔记，但没同时暂存 `index.md` | 索引与现状脱节 |
| 3 | 单次改动 ≥20 篇笔记，但没暂存 `session-notes/*.md` | 批量改动没有过程记录 |
| 4 | 新增 session-note，但没同时暂存 `session-notes/README.md` | 档案表越写越漂 |
| 5 | `references/` `wiki/references/` `instance-configs/` 下的笔记改了，但 frontmatter 没有 `verified: YYYY-MM-DD` | 配置速查最容易写死状态然后烂掉 |
| 6 | 暂存 diff 里出现凭据形态的串（`sk-` `ghp_` `AKIA` `PRIVATE KEY`） | 一眼看得出是密钥；宁可错拦（文档里写模式时给足上下文或用 `AMK_BYPASS`） |
| 7 | 全库 frontmatter 硬错误（重复 key / 块未闭合 / tags 挤一行或粘连键值对） | `amk.py fmcheck` 非 0 退出 |

第 7 道只在**本次有 .md 改动**时跑，几百篇约 0.3 秒。第 6 道**故意不回显命中原文** ——
回显就等于把凭据抄进终端日志和 CI 输出。

## 安装

```bash
cd ~/my-vault

# ① 目录整体接管（推荐：hook 跟着仓库走，改动可 review）
git config core.hooksPath adapters/hermes/git-hooks

# ② 或者复制进 .git/hooks（简单，但只在本机生效）
cp adapters/hermes/git-hooks/pre-commit .git/hooks/pre-commit
chmod +x .git/hooks/pre-commit           # Linux/macOS 必须；Windows 可跳过
```

> ⚠️ **`.git/hooks/` 不入版本控制** —— clone 别人的库后必须重跑一次安装命令。
> 用 ① 的话，hook 脚本本身在仓库里，安装只需要一条 `git config`。

## post-commit：提交后自动推送

和 `pre-commit` 配对：`pre-commit` 保证「提交的内容对」，`post-commit` 保证「提交真的上云了」。
记忆库最怕的不是写错，而是写对了却只躺在本地 —— 换机、磁盘坏、误删目录，一次全没。

```bash
# 同一个 hooksPath 目录，装了 pre-commit 就已经生效了
chmod +x adapters/hermes/git-hooks/post-commit   # Linux/macOS 需要

# 关闭
git config --local amk.autoPush false      # 本仓库永久关
AMK_AUTO_PUSH=0 git commit -m "..."        # 单次关

# 排障
AMK_AUTO_PUSH_DEBUG=1 git commit -m "..."  # 打印分支、代理模式、push 结果
```

它做的事，以及为什么每条都在：

| 行为 | 理由 |
|---|---|
| 变基 / 合并中间态、detached HEAD 不推 | 此时 HEAD 不是完整状态，推上去等于推半成品 |
| 远端有新提交（`non-fast-forward`）时 `pull --rebase --autostash` 后重试 | 两台机器 / 两个 agent 同时写同一库是常态；不处理就永远推不上去 |
| rebase 失败 → `rebase --abort` 回滚 | **本地提交绝不丢**：宁可这次不推，也不能把历史搞坏 |
| 推送失败只打印警告、不阻断其他操作 | hook 已提交完成，选错失败语义只会让人删 hook |
| `AMK_AUTO_PUSH_ACTIVE=1` 防递归 | hook 里的 `git pull/push` 自身不会再触发一遍 |
| 代理可选探测（`AMK_PROXY_PORT`） | 代理端口有没有开是环境问题；探不到就 unset 环境变量走直连，别硬塞失效的 proxy |

两个 Windows 专属参数：

```bash
export AMK_PROXY_PORT=<你的本地代理端口>   # 装了代理才设；不设=直连（Clash 系常见默认端口）
export AMK_GIT_SSL_BACKEND=openssl        # 可选覆盖；未设时 Windows 自动用 openssl
```

`AMK_GIT_SSL_BACKEND` 在 Windows（MINGW/MSYS/CYGWIN）上不设也会自动加 `openssl`；
Linux/macOS 手动设反而会失败（不少 Linux 的 git 只编译了 gnutls，不认这个后端）。
`AMK_PROXY_PORT` 仍需显式设置。

## 验证它真的在工作

别只看「装完了」，要看到它**拒绝**一次：

```bash
# 造一个必定被拒的提交：改记忆库笔记，但不暂存 changelog
echo "" >> agent-memory/facts/some-note.md
git add agent-memory/facts/some-note.md
git commit -m "test"        # 期望：ERROR: memory docs gate ... 缺 changelog.md index.md
git reset HEAD agent-memory/facts/some-note.md && git checkout -- agent-memory/facts/some-note.md
```

排障：`AMK_HOOK_DEBUG=1 git commit ...` 会打印解析到的 toplevel、路径前缀和暂存文件清单 ——
**如果闸门「通过」得太顺利，先跑这个**，多半是前缀写错导致一个文件都没匹配上。

## 配置

全部走环境变量，默认值适配「记忆库就是仓库根」与「记忆库在 `agent-memory/` 子目录」两种布局：

| 变量 | 默认 | 说明 |
|---|---|---|
| `AMK_VAULT_PREFIX` | `agent-memory/` | 记忆库在仓库内的路径前缀（**末尾斜杠要留**） |
| `AMK_VAULT_ROOT` | 前缀去掉尾部斜杠 | 传给 `amk.py fmcheck --vault` |
| `AMK_SESSION_DIR` | `session-notes/` | session-note 子目录名 |
| `AMK_CONFIG_DIRS` | `references/ wiki/references/ instance-configs/` | 必须带 `verified` 的目录，空格分隔 |
| `AMK_CLI` | `scripts/amk.py` | 不存在则跳过第 6 道闸门 |
| `AMK_BATCH_LIMIT` | `20` | 单次改动多少篇必须落 session-note |
| `AMK_BYPASS` | 未设 | 设为 `1` 跳过全部检查 |

记忆库直接是仓库根时：

```bash
git config core.hooksPath adapters/hermes/git-hooks
export AMK_VAULT_PREFIX=""                 # 或写进 shell profile
```

## 绕过

```bash
AMK_BYPASS=1 git commit -m "..."     # 跳过全部检查（打印一行 bypassed，留痕）
git commit --no-verify -m "..."      # git 原生绕过，hook 完全不跑
```

应急才用。**绕过之后要补**：下次提交前把 changelog / index / session-note 补齐，否则收尾文档永久缺失。

## 卸载

```bash
git config --unset core.hooksPath
# 或 rm .git/hooks/pre-commit
```

## 坑

| 坑 | 现象 | 处理 |
|---|---|---|
| **MSYS 路径静默失效** | Windows/git-bash 下 `git config core.hooksPath /d/proj/hooks` 后**提交毫无反应**，没有警告（`git hook run pre-commit` 报 `cannot find a hook named pre-commit`） | git.exe 是原生程序，不认 `/d/...`。用原生写法：`git config core.hooksPath "D:/proj/agent-memory-kit/adapters/hermes/git-hooks"`（git-bash 里用 `pwd -W` 取） |
| 中文文件名匹配不上 | 中文笔记「通过」得太快，闸门静默失效 | hook 里所有 `git diff` 必须带 `-c core.quotepath=false`，否则输出 `"agent-memory/\345…"` |
| GBK 终端乱码 | cmd.exe / PowerShell 里提示全是乱码 | 每个错误块**英文首行在前**、中文在后；关键信息不依赖中文可读性 |
| Windows 行尾 | hook 用 CRLF 时 `sh` 报 `\r: command not found` | 仓库 `.gitattributes` 保证 `* text=auto eol=lf` |
| 闸门 6 从不触发 | `AMK_CLI` 的默认路径不存在 | hook 静默跳过 fmcheck；把 `AMK_CLI` 指到真实路径（原生 `D:/…` 形式），或干脆删掉那一段 |
| hook 没生效 | 提交毫无反应 | `git config --get core.hooksPath` 是否为空；路径是否原生形式；`pre-commit` 是否有可执行位（Linux/macOS） |
