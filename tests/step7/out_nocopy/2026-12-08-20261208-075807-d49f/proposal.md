# dream 提案 — 2026-12-08

- run: `20261208-075807-d49f`
- vault: `<PROJECT_DIR>\agent-memory-kit\tests\step7\vault`
- state.db: `state.db`
- 扫描: **4 篇** | contradicted **2** · stale **1** · unverifiable **1**

> 本目录只含提案。写入 L1 必须执行 `amk.py dream-apply <run-dir> --yes`，
> 且 apply 会校验目标文件的 sha256 与生成提案时一致。

## 需要人工判断的条目

### p001 `agent-memory/facts/test-contradicted.md` — **contradicted** / high

- fact_type: `unknown` · verified: `2026-11-01`（37 天前）
- 声称（第 4 行）：``freellmapi` 的端口是 8080。`
- 证据：2026-11-20 10:00 `fixture-contra` message #2 (role=tool)
  > {"output": "freellmapi server started, listening on port 3001", "exit_code": 0}
- 证据里的值：**3001**（声称的是 8080）
- 建议改法：``freellmapi` 的端口是 8080。` → ``freellmapi` 的端口是 3001。`

### p003 `agent-memory/facts/test-loop.md` — **contradicted** / high

- fact_type: `unknown` · verified: `2026-11-01`（37 天前）
- 声称（第 4 行）：``ledgerd` 的端口是 7890。`
- 证据：2026-11-20 22:01 `fixture-loop` message #7 (role=tool)
  > 1|# 代理端口备份 2| 3|`ledgerd` 的端口是 8080。 4| 5|旧笔记，2026-09 记录。
- 证据里的值：**8080**（声称的是 7890）
- 建议改法：``ledgerd` 的端口是 7890。` → ``ledgerd` 的端口是 8080。`

### p004 `agent-memory/facts/test-stale.md` — **stale** / medium

- fact_type: `unknown` · verified: `2026-11-01`（37 天前）
- 声称（第 4 行）：``qmd` 的版本是 v2.5.0。`
- 证据：2026-11-25 15:00 `fixture-stale` message #3 (role=user)
  > qmd version v2.5.3 installed successfully, 旧的是 v2.5.0
- 证据里的值：**v2.5.3**（声称的是 v2.5.0）
- 建议改法：``qmd` 的版本是 v2.5.0。` → ``qmd` 的版本是 v2.5.3。`

## unverifiable（不产出提案）

| id | 目标 | fact_type | 原因 |
|---|---|---|---|
| p002 | `agent-memory/facts/test-copy.md` | unknown | 扫了 4 个实体，无对立值证据（候选会话全是读过本文的抄写型） |
