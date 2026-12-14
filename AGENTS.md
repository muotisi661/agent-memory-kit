# AGENTS.md — 给 AI agent 的仓库须知

> 本文件是给 agent 读的，不是给人读的。clone 后**第一步**照它执行。
> 人看的说明在 `README.md`，方法论在 `docs/`。

## clone 后必做（三条）

```bash
# 1) 装上 git 硬闸门。不装 = 一条闸门都没有，而且不会有任何报错
git config core.hooksPath adapters/hermes/git-hooks
chmod +x adapters/hermes/git-hooks/pre-commit adapters/hermes/git-hooks/post-commit   # Linux/macOS 需要；Windows 可跳过

# 2) 让 git 原样输出中文文件名。默认 quotepath=true 时闸门对中文笔记静默失效
git config core.quotepath false

# 3) 验证闸门真的在拦（必须看到「被拒绝」，不能只看装完了）
echo '{"pid": 0}' > .dream-lock
git commit --allow-empty -m probe        # 预期：ERROR: dream is running. Commit blocked. 退出码 1
rm .dream-lock
```

Windows 上 `core.hooksPath` **必须用原生路径**（`D:/proj/...`）。写成 MSYS 的 `/d/proj/...` 时
git 会静默找不到 hook —— 没有警告，提交照过。

## 仓库结构

| 路径 | 内容 | 改动约束 |
|---|---|---|
| `docs/01-10` | 方法论正本 | 改一处要同步 README 与相关 docs 的引用 |
| `scripts/amk.py` | 单文件 CLI，零第三方依赖 | 改完必须跑 `tests/step7-13` 全绿 |
| `adapters/hermes/` | Hermes 接入片段 + git hooks | 改 hook 必须同步 `tests/step13` |
| `examples/sample-vault/` | 脱敏样例库 | `amk.py lint` / `fmcheck` 必须 0 错 |
| `tests/step7-13/` | 回归套件，fixture 由脚本现造 | 不可依赖外部状态；生成物已被 `.gitignore` 排除 |

## 改这套 kit 的硬规则

1. **改 `amk.py` 之前先跑一遍基线**（step7-13），改完再跑一遍。没有基线就分不清「本来就红」和「被你改红」。
2. **测试不许写死日期**。断言里用 `date.today()`（曾把 `2026-12-08` 写进断言，隔天必红）。
3. **测试不许依赖残留状态**。每个 step 用 `rebuild.sh` 或自己 `rm -rf` 造 fixture；跑之前残留的
   `work/` / `remote.git/` 会让「自动推送」这类用例误报失败。
4. **改闸门必须改 `tests/step13`**：新增一道闸门要同时加「该拦」和「不该拦」两个用例。
5. **提交前跑脱敏扫描**（公开仓库）：

   ```bash
   rg -n -i '(AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY-----)' -g '!.git' .
   rg -n 'C:\\Users|C:/Users/|/home/[a-z]|<你的本机盘符路径>' -g '!.git' .
   ```

6. **文档里的数字不手写**：篇数/占用率这类会变的数字放进 `<!-- AUTO:STATS -->` 块，由
   `amk.py refresh-index --write` 现算；手写必然过期。
7. **改完文档查链接**：所有 markdown 相对链接的目标必须存在，否则读者点开就是 404。
   跑一遍 `doccheck`（或自查）：`rg -n '\]\((?!https?:)' --pcre2 *.md docs/*.md adapters/**/*.md`。

## 闸门被拒时怎么处理

| 拒因 | 处理 |
|---|---|
| `dream is running. Commit blocked.` | 按 lock 里的 pid 确认 dream 已死，删 `.dream-lock` 再提交。不要 `--no-verify` |
| `memory docs gate ... missing: changelog.md index.md` | 补 changelog 顶部一条 + index 的「最近更新」，再一起暂存 |
| `missing: session-note(N 篇改动)` | 单次 ≥20 篇改动要落一篇 `session-notes/YYYY-MM-DD-主题.md` |
| `missing: session-notes/README.md(新档案未登记)` | 在档案表补一行 |
| `config docs changed without a 'verified:' field` | 给该文件 frontmatter 加 `verified: <今天>`，顺手把状态句改成现查命令 |
| `possible credential(s) in the staged diff` | 值改成「去哪查」的指针。文档里写模式说明不算违规（长串阈值 20+） |
| `frontmatter hard errors` | 看报错行：重复 `tags:` 块 / tags 挤一行 / 标签与键值对粘连 |

`AMK_BYPASS=1` 是一次性应急出口，会打印一行 `bypassed` 留痕。绕过之后要补。

## dream 输出怎么读

`amk.py dream` 报 `0 contradicted / 0 stale / N unverifiable` 时的意思是
**「这 N 篇里没有能被当前版本判定为过时的声明」**，不是「N 篇都验证过了」。

- Phase 3 只判**端口 / 版本**两类声明；路径存在性、命令可用性、配置值都判不了 —— 那属于 `verify`。
- 看到 dream 零产出**不要**当成「记忆库健康已确认」。零产出的另一种解释是「这一版压根判不了」。

## 发版

```bash
# 1. CHANGELOG 加 Unreleased 段 → 改成正式版本号
# 2. 全量测试 + 脱敏扫描（见上）
git tag -a v0.1.x -m "v0.1.x — 一句话"
git push origin main && git push origin v0.1.x
# 3. Release 附件用 tag 打 source zip，不要用工作树
git archive --format=zip --prefix=agent-memory-kit-0.1.x/ -o agent-memory-kit-0.1.x.zip v0.1.x
```

发完要用匿名方式复验：`GET /releases/tags/vX` 里 asset 的 `state` 与 `size`，
再下载回来比 sha256。上传返回 201 不等于资产可用。
