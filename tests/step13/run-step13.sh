#!/usr/bin/env bash
# Step 13 回归：adapters/hermes/git-hooks/pre-commit 硬闸门
#   拦截七种情形 + 三种该放行的情形 + AMK_BYPASS 应急出口
set -uo pipefail
cd "$(dirname "$0")"

# 原生程序（git.exe / python.exe）不认 MSYS 的 /d/... 路径：hooksPath 与 AMK_CLI 必须用 D:/... 形式
TOP="$(cd ../.. && { pwd -W 2>/dev/null || pwd; })"
HOOKDIR="$TOP/adapters/hermes/git-hooks"
AMK="$TOP/scripts/amk.py"
export AMK_CLI="$AMK"
W="work"
OUTF="${TMPDIR:-/tmp}/amk-step13-last.out"   # 中间输出放临时目录，别落进仓库

rm -rf "$W"
mkdir -p "$W/agent-memory/facts" "$W/agent-memory/session-notes" "$W/references"
cd "$W"
git init -q .
git config user.email "t@example.com"
git config user.name "t"
git config core.hooksPath "$HOOKDIR"

# 本地 bare 仓库当 origin，验证 post-commit 自动推送（不走网络，也不需要凭据）
rm -rf ../remote.git ../other
git init -q --bare ../remote.git
git remote add origin "$(cd ../remote.git && { pwd -W 2>/dev/null || pwd; })"

cat > agent-memory/changelog.md <<'EOF'
---
tags:
  - changelog
---

# 更新日志
EOF
cat > agent-memory/index.md <<'EOF'
---
tags:
  - index
---

# 索引
EOF
cat > agent-memory/facts/a.md <<'EOF'
---
tags:
  - fact
---

# a
EOF
cat > agent-memory/session-notes/README.md <<'EOF'
---
tags:
  - index
---

# 档案表
EOF
cat > references/x.md <<'EOF'
---
tags:
  - reference
verified: 2026-12-01
---

# x
EOF

git add -A && git commit -q --no-verify -m baseline

fails=0
run() {   # run <fail|pass> <描述> [输出关键字] [环境变量赋值]
  local want="$1" desc="$2" key="${3:-}" envp="${4:-}"
  local out rc ok=0
  env $envp git commit -q -m "case: $desc" > "$OUTF" 2>&1
  rc=$?
  out="$(cat "$OUTF")"
  if [ "$want" = "fail" ]; then
    [ $rc -ne 0 ] || { echo "  FAIL  $desc（本应被拒绝，却提交成功）"; fails=$((fails+1)); }
    if [ $rc -ne 0 ] && [ -n "$key" ] && ! printf '%s' "$out" | grep -q "$key"; then
      echo "  FAIL  $desc（被拒但不是预期闸门，缺关键字: $key）"; sed 's/^/        /' "$OUTF" | head -8; fails=$((fails+1))
    elif [ $rc -ne 0 ]; then
      echo "  PASS  $desc（被拒绝）"
    fi
  else
    if [ $rc -eq 0 ]; then
      echo "  PASS  $desc（放行）"
    else
      echo "  FAIL  $desc（本应放行，却被拒绝）"; sed 's/^/        /' "$OUTF" | head -8; fails=$((fails+1))
    fi
  fi
  # 回到 baseline：丢弃改动、未跟踪文件与索引状态
  git reset -q --hard HEAD >/dev/null 2>&1
  git clean -fdq . >/dev/null 2>&1
}

echo "════════ 0. baseline 已建（--no-verify 绕过自身闸门）════════"

echo "════════ 1. dream 运行中禁止提交 ════════"
printf '{"pid": 4242, "vault": "agent-memory"}\n' > .dream-lock
printf '\n追加\n' >> agent-memory/facts/a.md
git add -A
run fail "存在 .dream-lock 时拒绝" "dream is running"

echo "════════ 2. 收尾文档闸门 ════════"
printf '\n追加\n' >> agent-memory/facts/a.md
git add -A
run fail "改了笔记但没带 changelog/index" "memory docs gate"

printf '\n追加\n' >> agent-memory/facts/a.md
printf '\n- 一条\n' >> agent-memory/changelog.md
printf '\n- 一条\n' >> agent-memory/index.md
git add -A
run pass "changelog + index 齐了"

echo "════════ 3. 批量改动必须有 session-note ════════"
for i in $(seq 1 20); do printf '\n追加 %s\n' "$i" >> "agent-memory/facts/f$i.md"; done
printf '\n- 一条\n' >> agent-memory/changelog.md
printf '\n- 一条\n' >> agent-memory/index.md
git add -A
run fail "改动 20 篇却无 session-note" "session-note"

echo "════════ 4. 新 session-note 必须登记 README ════════"
printf -- '---\ntags:\n  - session-note\n---\n\n# 当日记录\n' > agent-memory/session-notes/2026-12-14-主题.md
printf '\n- 一条\n' >> agent-memory/changelog.md
printf '\n- 一条\n' >> agent-memory/index.md
git add -A
run fail "新 session-note 未登记 README" "README.md"

printf -- '---\ntags:\n  - session-note\n---\n\n# 当日记录\n' > agent-memory/session-notes/2026-12-14-主题.md
printf '# 档案表\n\n| 文件 | 一句话 |\n|---|---|\n| 2026-12-14-主题.md | 测试 |\n' > agent-memory/session-notes/README.md
printf '\n- 一条\n' >> agent-memory/changelog.md
printf '\n- 一条\n' >> agent-memory/index.md
git add -A
run pass "session-note + README 登记齐了"

echo "════════ 5. 配置速查类必须带 verified ════════"
printf -- '---\ntags:\n  - reference\n---\n\n# x\n' > references/x.md
git add -A
run fail "references 改了却没 verified" "verified"

printf -- '---\ntags:\n  - reference\nverified: 2026-12-14\n---\n\n# x\n' > references/x.md
git add -A
run pass "references 带 verified"

echo "════════ 6. frontmatter 硬错误（fmcheck）════════"
printf -- '---\ntags:\n  - fact\ntags:\n  - project\n---\n\n# 坏 frontmatter\n' > agent-memory/facts/bad.md
printf '\n- 一条\n' >> agent-memory/changelog.md
printf '\n- 一条\n' >> agent-memory/index.md
git add -A
run fail "重复 tags 键被 fmcheck 拦住" "frontmatter"

echo "════════ 7. 凭据形态拦截 ════════"
TOK="sk-$(printf 'A%.0s' $(seq 1 32))"
printf '
- token: %s
' "$TOK" >> agent-memory/facts/a.md
printf '
- 一条
' >> agent-memory/changelog.md
printf '
- 一条
' >> agent-memory/index.md
git add -A
run fail "暂存内容含 sk- 长串被拦" "credential"

echo "════════ 8. 文档里写「模式说明」不算凭据 ════════"
printf '
- 凭据形如 sk-<32 位> 的一律不写值，只写去哪查
' >> agent-memory/facts/a.md
printf '
- 一条
' >> agent-memory/changelog.md
printf '
- 一条
' >> agent-memory/index.md
git add -A
run pass "只描述模式、不含真值"

echo "════════ 9. 应急出口 ════════"
printf '\n追加\n' >> agent-memory/facts/a.md
git add -A
run pass "AMK_BYPASS=1 绕过全部检查" "" "AMK_BYPASS=1"

echo "════════ 10. 中文文件名不被 quotepath 影响 ════════"
printf -- '---\ntags:\n  - fact\n---\n\n# 中文笔记\n' > "agent-memory/facts/中文笔记.md"
git add -A
run fail "中文路径笔记同样被拦（quotepath=false 生效）" "memory docs gate"

echo "════════ 11. post-commit 自动推送 ════════"
BR="$(git symbolic-ref --short HEAD)"
REMOTE_HEAD="$(git -C ../remote.git rev-parse --verify "refs/heads/$BR" 2>/dev/null || echo none)"
LOCAL_HEAD="$(git rev-parse HEAD)"
if [ "$REMOTE_HEAD" = "$LOCAL_HEAD" ]; then
  echo "  PASS  baseline 提交后自动推到 origin"
else
  echo "  FAIL  自动推送没生效（remote=$REMOTE_HEAD local=$LOCAL_HEAD）"; fails=$((fails+1))
fi

echo "  提交一次带内容的改动（非 .md，不触发闸门）"
echo "probe" > scratch.txt && git add scratch.txt
git commit -q -m "auto push probe"
LOCAL_HEAD="$(git rev-parse HEAD)"
REMOTE_HEAD="$(git -C ../remote.git rev-parse --verify "refs/heads/$BR" 2>/dev/null || echo none)"
if [ "$REMOTE_HEAD" = "$LOCAL_HEAD" ]; then
  echo "  PASS  新提交同样自动推送"
else
  echo "  FAIL  新提交没推上去（remote=$REMOTE_HEAD local=$LOCAL_HEAD）"; fails=$((fails+1))
fi

echo "  AMK_AUTO_PUSH=0 时不推"
echo "probe2" >> scratch.txt && git add scratch.txt
AMK_AUTO_PUSH=0 git commit -q -m "no push probe"
AFTER_OFF="$(git -C ../remote.git rev-parse --verify "refs/heads/$BR" 2>/dev/null || echo none)"
if [ "$AFTER_OFF" = "$REMOTE_HEAD" ]; then
  echo "  PASS  AMK_AUTO_PUSH=0 生效（远端未动）"
else
  echo "  FAIL  AMK_AUTO_PUSH=0 无效"; fails=$((fails+1))
fi

echo "  远端分叉时 pull --rebase 后重试"
git clone -q ../remote.git ../other 2>/dev/null
( cd ../other && git config user.email o@example.com && git config user.name o   && git checkout -q -B "$BR" && echo other > other.txt && git add other.txt   && git commit -q -m "from other machine" && git push -q origin "$BR" )
echo "probe3" >> scratch.txt && git add scratch.txt
git commit -q -m "diverged probe" > ../last2.out 2>&1
MERGED="$(git -C ../remote.git log --oneline "refs/heads/$BR" 2>/dev/null | grep -c 'from other machine')"
LOCAL_HEAD="$(git rev-parse HEAD)"
REMOTE_HEAD="$(git -C ../remote.git rev-parse --verify "refs/heads/$BR" 2>/dev/null || echo none)"
if [ "$LOCAL_HEAD" = "$REMOTE_HEAD" ] && [ "$MERGED" = "1" ]; then
  echo "  PASS  分叉后 rebase 并推送成功（两边的提交都在远端）"
else
  echo "  FAIL  分叉处理失败（remote=$REMOTE_HEAD local=$LOCAL_HEAD other_commits=$MERGED）"
  sed 's/^/        /' ../last2.out | tail -8; fails=$((fails+1))
fi

echo
if [ "$fails" -eq 0 ]; then
  echo "✔ Step 13 全部通过（11 个闸门用例 + 4 项自动推送）"
  exit 0
else
  echo "❌ Step 13 有 $fails 项失败"
  exit 1
fi
