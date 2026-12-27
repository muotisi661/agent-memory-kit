#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
amk.py — Agent Memory Kit 命令行工具

单文件、零第三方依赖、Python 3.9+。
命令：init / lint / fmcheck / boot / promote / stats / archive / gc / audit-entities /
      dream / dream-apply / dream-status / dream-semantic / verify / stamp / refresh-index

设计原则：所有操作都是幂等的，任何会改动文件的操作都支持 --dry-run。
"""

from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

__version__ = "0.1.3"

# ---------------------------------------------------------------- 常量

DEFAULT_LIMIT = 2200          # L0 硬上限（字符）
DEFAULT_TARGET = 60           # promote 的目标占用率
MAX_LINE = 120                # L0 单行长度线
PROMOTE_LEN = 200             # 单条超过这个长度就该下沉

# sessions.retention_days 的安全下限：Hermes 的 cutoff = now - retention_days*86400，
# 0 不是"关闭"而是"全部已结束会话立即到期"（实测 0 → 删 1066 个会话，90 → 删 510 个）。
# 唯一关闭开关是 sessions.auto_prune: false；这里再要求保留期长到无害，构成双保险。
RETENTION_SAFE_MIN = 36500    # 100 年

KERNEL_DIR = "kernel"
MEMORY_DIR = "memory"
L1_SUBDIRS = [
    "user-profiles",
    "facts",
    "procedures",
    "session-notes",
    "context-snapshots",
]

# flat 布局：真实库是 vault/agent-memory/{facts,procedures,...}，L0 在 Hermes 配置目录里
FLAT_DIR = "agent-memory"
FLAT_SUBDIRS = ["facts", "procedures", "user-profiles", "session-notes", "context-snapshots", "patches"]
DEFAULT_USER_LIMIT = 1375     # USER.md 的独立配额（MEMORY.md 用 DEFAULT_LIMIT=2200）


def l0_paths(args):
    """返回 (MEMORY.md, USER.md)。flat 布局默认取 Hermes 配置目录下的 memories/。"""
    if getattr(args, "l0_path", None):
        mem = Path(args.l0_path).expanduser()
    else:
        mem = default_config_path().parent / "memories" / "MEMORY.md"
    return mem, mem.parent / "USER.md"


def l0_usage(args):
    """L0 逐文件占用（正文，不含 frontmatter）。MEMORY 和 USER 各自有独立配额。"""
    mem, user = l0_paths(args)
    lim = getattr(args, "limit", DEFAULT_LIMIT) or DEFAULT_LIMIT
    ulim = getattr(args, "user_limit", DEFAULT_USER_LIMIT) or DEFAULT_USER_LIMIT
    out = []
    for p, l in ((mem, lim), (user, ulim)):
        if p.exists():
            _, body = split_frontmatter(read_text(p))
            out.append((p.name, len(body.strip()), l))
    return out, mem.parent

# 标准标签词表（lint 用来提醒，不强制失败）
CANON_TAGS = {
    "user", "profile", "config", "fact", "workflow", "procedure",
    "project", "decision", "pitfall", "archive", "reference", "system",
}

# 类型标签：每篇笔记必须至少有一个（决定"这是什么"），且不该堆砌 >2 个。
# 领域/专有名词标签（proxy、freellmapi、whisper…）不在此表内，也不受限 —— 它们是检索抓手。
TYPE_TAGS = {
    "reference", "concept", "entity", "record", "conversation", "session-note",
    "workflow", "procedure", "report", "douyin-transcript", "snapshot",
    "changelog", "index", "template", "todo", "config", "pitfall", "idea",
    "auto-stub", "profile", "archive",
}

# 易腐值：出现这些就说明在记录会变的值
PERISHABLE_RE = re.compile(
    r"(端口|password|passwd|密码|token|api[_ ]?key|密钥|secret|"
    r"v\d+\.\d+\.\d+|localhost:\d+|127\.0\.0\.1:\d+|:\d{2,5}\b)",
    re.IGNORECASE,
)
# 保护类：包含这些的条目绝不自动下沉
PROTECT_RE = re.compile(
    r"(必须|禁止|绝不|绝对|不要|安全|红线|删除|rm |rm-|凭据|隐私|泄露)"
)
STEP_RE = re.compile(r"(^\s*\d+\.\s|^\s*[-*]\s|\n\s*\d+\.\s)", re.MULTILINE)
POINTER_RE = re.compile(r"(详见|见 |参见|部署在|位于)\s*[`\[]?([\w\-./]+\.md)")

C_RESET, C_RED, C_YEL, C_GRN, C_DIM, C_BOLD = (
    "\033[0m", "\033[31m", "\033[33m", "\033[32m", "\033[2m", "\033[1m"
)


def color(s: str, c: str, enabled: bool) -> str:
    return f"{c}{s}{C_RESET}" if enabled else s


def use_color() -> bool:
    return sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


# ---------------------------------------------------------------- 文件读写

def read_text(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="replace")


def write_text(p: Path, s: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(s, encoding="utf-8", newline="\n")


def default_config_path() -> Path:
    """Hermes 配置文件的默认位置（与 amk.py 自身无关，按平台探测）。"""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "hermes" / "config.yaml"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "hermes" / "config.yaml"
    return Path.home() / ".config" / "hermes" / "config.yaml"


def read_sessions_config(cfg_path: Path):
    """从 config.yaml 抠出 sessions.auto_prune / retention_days。

    零第三方依赖：只做行级正则，不解析整份 YAML。
    返回 {"auto_prune": bool|None, "retention_days": int|str|None}；文件不存在返回 None。
    """
    if not cfg_path.exists():
        return None
    text = read_text(cfg_path)
    m = re.search(r"^sessions:\s*$((?:\n[ \t].*|\n)*)", text, re.MULTILINE)
    if not m:
        return {}
    block = m.group(1)
    out = {"auto_prune": None, "retention_days": None}
    m2 = re.search(r"^[ \t]+auto_prune:\s*(\S+)", block, re.MULTILINE)
    if m2:
        out["auto_prune"] = m2.group(1).strip().lower() in ("true", "yes", "1", "on")
    m2 = re.search(r"^[ \t]+retention_days:\s*(\S+)", block, re.MULTILINE)
    if m2:
        raw = m2.group(1).strip()
        try:
            out["retention_days"] = int(raw)
        except ValueError:
            out["retention_days"] = raw
    return out


def estimate_prune_count(db_path: Path, retention_days: int):
    """只读模拟：按 Hermes 的 cutoff 规则算这一档保留期会删掉多少已结束会话。

    规则见 hermes_state_maintenance.py：cutoff = now - retention_days*86400，
    候选 = ended_at IS NOT NULL 且「最后活动时间」早于 cutoff。
    返回 None 表示无法计算（库不存在 / 打不开 / 参数不是整数）。
    """
    if not isinstance(retention_days, int) or not db_path.exists():
        return None
    try:
        import sqlite3
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            cur = con.cursor()
            cur.execute("PRAGMA busy_timeout=5000")
            last_active = (
                "MAX(COALESCE(s.last_activity_at,0), "
                "COALESCE((SELECT MAX(timestamp) FROM messages m WHERE m.session_id=s.id),0), "
                "COALESCE(s.started_at,0))"
            )
            cutoff = datetime.now().timestamp() - retention_days * 86400
            cur.execute(
                f"SELECT COUNT(*) FROM sessions s WHERE s.ended_at IS NOT NULL AND {last_active} < ?",
                (cutoff,),
            )
            return cur.fetchone()[0]
        finally:
            con.close()
    except Exception:
        return None


# ---------------------------------------------------------------- dream: 实体抽取

# 工具名：出现在反引号里但没有任何检索价值（实测 terminal 命中 3087 条、execute_code 2989 条）
TOOL_BLACKLIST = {
    "terminal", "execute_code", "memory", "grep", "patch", "read_file", "write_file",
    "search_files", "session_search", "cronjob", "cronjob_manage", "skill_view",
    "skill_manage", "browser_exec", "web_search", "web_extract", "vision_analyze",
    "text_to_speech", "delegate_task", "clarify", "todo_list", "process_manage",
    "tool_search", "tool_describe", "tool_call", "manage_connections", "computer_use",
    "mcp_obsidian", "glob", "ls", "cat", "echo", "rg",
}
# frontmatter 字段名（实测 verified 命中 319 条）
FIELD_BLACKLIST = {
    "tags", "date", "verified", "source_session", "source_link", "source",
    "model", "status", "last_status", "last_error", "failure_streak",
    "migrated", "description", "title", "limit", "kind", "created",
}
# 类型豁免：精确标识符即使跨 >N 个会话也保留（IP / 绝对路径 / hex id / 版本号）
EXEMPT_KINDS = {"ip", "path", "hexid", "version", "url"}
EXEMPT_PATTERNS = [
    re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$"),          # IP
    re.compile(r"^[A-Za-z]:[\\/].+"),                   # Windows 绝对路径
    re.compile(r"^/[\w.\-/]{4,}$"),                     # POSIX 绝对路径
    re.compile(r"^[a-f0-9]{10,16}$", re.I),             # hex / cron id
    re.compile(r"^v?\d+\.\d+\.\d+$"),                   # 版本号
    re.compile(r"^https?://.+"),                        # URL
]
ENTITY_N_THRESHOLD = 30        # 命中会话数超过它就丢弃（豁免类型除外）

# 出现频率极高、跨主题无区分度的地址/词（即使属于豁免类型也丢）
BAN_ENTITIES = {
    "127.0.0.1", "0.0.0.0", "localhost", "::1",
    "255.255.255.0", "192.168.1.1",
    # 状态码 / 字段值 / 模型名：出现频率高且不指向任何配置事实
    "ret=-2", "message_id", "deepseek-flash", "deepseek-v4-flash", "spark-x2.6",
    "mimo-v2.5-pro", "qwen2.5:7b", "auto", "none",
}

# 中文双字词后跟的标识符（D1：<3 字符的中文词不直接作实体，改为向后取标识符）
CN_CONTEXT_RE = re.compile(r"(?:端口|路径|版本|命令|服务|地址)\s*[:：]?\s*([A-Za-z0-9._\-/:\\]{3,60})")
PORT_CTX_RE = re.compile(r"port|端口|listen|:\s*\d", re.IGNORECASE)


def is_exempt(entity: str, kind: str) -> bool:
    """是否豁免区分度阈值（精确标识符）。"""
    if kind in EXEMPT_KINDS:
        return True
    return any(p.match(entity) for p in EXEMPT_PATTERNS)


def extract_entities(text: str, limit: int = 40) -> list:
    """从笔记正文抽取可检索实体，返回 [(entity, kind)]（已去重 + 硬过滤）。

    设计依据（2026-12-08 实测，见 facts 审计报告）：
    - FTS5 trigram 的 MATCH '"<s>"' 把引号内**一切**当字面短语：`*` `(` `)` `^` `:` `\\`
      都**不需要**转义。反过来「把特殊字符替换成空格」是有害的 —— `qqbot:<CHAT_ID>`
      会从 61 条命中变成 0 条，`foo*` 会从 2 条变成 327 条（退化成泛词）。
    - 唯一无法安全表达的是实体自身含双引号：FTS5 会在那里断开短语产生误匹配
      （实测 '"say "hello""' 命中的是 JSON 里的无关片段）→ 直接丢弃。
    """
    out: list = []
    seen: set = set()

    def add(e: str, kind: str) -> None:
        e = e.strip().strip("`'\"“”「」，。；;、）)】]").rstrip(":：")
        if not e or len(e) < 3:
            return
        # 含引号（FTS5 短语无法表达）/ 省略号（原文不连续）/ 占位符（尖括号、方括号、YYYY-MM）→ 丢弃
        if any(c in e for c in '<>|"[]') or "..." in e or "…" in e:
            return
        if "YYYY" in e or "XX" in e or "xxx" in e.lower():
            return
        low = e.lower()
        if low in seen or low in TOOL_BLACKLIST or low in FIELD_BLACKLIST or low in BAN_ENTITIES:
            return
        if low.startswith(("browser_", "web_", "mcp__", "mcp_obsidian_")):
            return
        if re.fullmatch(r"[\W_]+", e):                     # 纯符号
            return
        # 纯小写英文短词（含前导点）= 泛词（disabled / .disabled / static / systemctl / loading）
        # 但反引号里的（kind=code）是作者明确标注的专有名词，不算泛词
        # （实测 `ledgerd` / `mihomo` / `ollama` 这类 3–8 字符服务名被一刀切误杀）
        if re.fullmatch(r"[.\-]?[a-z]{3,8}", e) and kind != "code" and not is_exempt(e, kind):
            return
        seen.add(low)
        out.append((e, kind))

    # 1) IP
    for m in re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text):
        add(m, "ip")
    # 2) URL（必须先于路径，否则 https://x 会被盘符规则切成 p://x）
    for m in re.findall(r"https?://[^\s'\"`)\]>，。；]+", text):
        add(m, "url")
    # 3) 绝对路径：盘符后**单个**分隔符（排除 p:// 这类 URL 残片），POSIX 路径要求前面不是冒号
    for m in re.findall(r"[A-Za-z]:[\\/](?![\\/])[^\s'\"`|<>*?]{3,90}", text):
        add(m, "path")
    for m in re.findall(r"(?<![:\w])(?:^|[\s（(`])(/[\w.\-]{2,}(?:/[\w.\-]+)+)", text):
        add(m, "path")
    # 4) 版本号（排除 IP 前缀：127.0.0.1 会被 `\bv?\d+\.\d+\.\d+\b` 切成 127.0.0）
    _ips = re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text)
    _ip_prefixes = {ip[:i] for ip in _ips for i in range(5, len(ip))}
    for m in re.findall(r"\bv?\d+\.\d+\.\d+\b", text):
        if m in _ip_prefixes:
            continue
        add(m, "version")
    # 5) hex / cron id
    for m in re.findall(r"\b[a-f0-9]{10,16}\b", text):
        add(m, "hexid")
    # 6) 中文双字词后跟的标识符
    for m in CN_CONTEXT_RE.findall(text):
        add(m, "cn-ctx")
    # 7) 端口（4–5 位数字 + 上下文含 port/端口/listen/:）
    for m in re.finditer(r"\b(\d{4,5})\b", text):
        ctx = text[max(0, m.start() - 60): m.end() + 40]
        if PORT_CTX_RE.search(ctx):
            add(m.group(1), "port")
    # 8) 行内代码（优先级最低，最后收）
    for m in re.findall(r"`([^`\n]{3,80})`", text):
        parts = m.strip().split()
        add(parts[0] if parts else m.strip(), "code")

    return out[:limit]


def open_state_db(db_path: Path):
    """只读打开 state.db（WAL 下可与 Hermes 并发读写）。"""
    import sqlite3
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    con.execute("PRAGMA busy_timeout=5000")
    return con


def fts_entity_hits(cur, entity: str, top: int = 3, before_ts=None,
                    exclude_sources=("cron", "subagent"), after_ts=None):
    """查一个实体的命中：返回 (总条数, 会话数, [(session_id, 命中条数), ...])。

    角色过滤：NOT IN ('assistant', 'session_meta') —— assistant 占命中的 52~55%，
    是模型自己的推测，不能当证据；user + tool 才是（tool 是命令实测输出）。

    before_ts：只要早于这个时间戳的会话。dream 用它排除"当前正在讨论"的会话 ——
    否则刚写的问卷/审计报告会把自己贴过的路径变成 top1 证据（实测踩到过）。
    """
    expr = '"' + entity + '"'
    conds = ["m.role NOT IN ('assistant', 'session_meta')"]
    p1 = [expr]
    if before_ts is not None:
        conds.append("s.started_at < ?")
        p1.append(before_ts)
    if after_ts is not None:
        conds.append("s.started_at >= ?")
        p1.append(after_ts)
    if exclude_sources:
        conds.append("s.source NOT IN (" + ",".join("?" * len(exclude_sources)) + ")")
        p1.extend(exclude_sources)
    where = " AND ".join(conds)
    cur.execute(
        f"""SELECT COUNT(*), COUNT(DISTINCT m.session_id) FROM messages_fts_trigram f
           JOIN messages m ON m.id = f.rowid
           JOIN sessions s ON s.id = m.session_id
           WHERE f.messages_fts_trigram MATCH ? AND {where}""",
        p1,
    )
    total, nsess = cur.fetchone()
    cur.execute(
        f"""SELECT m.session_id, COUNT(*) AS n, MIN(s.started_at) AS t0
           FROM messages_fts_trigram f
           JOIN messages m ON m.id = f.rowid
           JOIN sessions s ON s.id = m.session_id
           WHERE f.messages_fts_trigram MATCH ? AND {where}
           GROUP BY m.session_id ORDER BY n DESC LIMIT ?""",
        p1 + [top],
    )
    rows = cur.fetchall()

    # 最早出现该实体的会话：对"配置类 fact"来说，首次配置那次往往才是来源，
    # 而按命中数排序会偏向"搬运/整理类"会话（实测 cron id 的 top1 全是知识库整理会话）。
    cur.execute(
        f"""SELECT m.session_id, MIN(s.started_at) AS t0, COUNT(*) AS n
           FROM messages_fts_trigram f
           JOIN messages m ON m.id = f.rowid
           JOIN sessions s ON s.id = m.session_id
           WHERE f.messages_fts_trigram MATCH ? AND {where}
           GROUP BY m.session_id ORDER BY t0 ASC LIMIT 1""",
        p1,
    )
    earliest = cur.fetchone()
    return total, nsess, rows, earliest


def session_msg_count(cur, sid: str, cache: dict) -> int:
    """会话总消息数（密度归一化的分母），同一会话只查一次。"""
    if sid not in cache:
        cur.execute("SELECT COUNT(*) FROM messages WHERE session_id=?", (sid,))
        cache[sid] = cur.fetchone()[0] or 1
    return cache[sid]


def is_copying_session(cur, sid: str, note_name: str, note_ts, cache: dict) -> bool:
    """该会话是否「读过这篇 note 全文」—— 读过就排除，因为它的命中密度反映的是抄写完整度。

    判定：assistant 消息的 tool_calls 里有 read_file / search_files，且 arguments 里出现
    note 文件名。规则只在 note 已存在之后才成立（会话早于 note 的 date 不算抄写）。
    """
    key = (sid, note_name)
    if key in cache:
        return cache[key]
    cache[key] = False
    if note_ts is not None:
        cur.execute("SELECT started_at FROM sessions WHERE id=?", (sid,))
        r = cur.fetchone()
        if r and r[0] and r[0] < note_ts:
            return False                      # note 那时还没写出来
    cur.execute(
        """SELECT tool_calls FROM messages
           WHERE session_id=? AND role='assistant' AND tool_calls IS NOT NULL
             AND (tool_calls LIKE '%read_file%' OR tool_calls LIKE '%search_files%'
                  OR tool_calls LIKE '%grep%' OR tool_calls LIKE '%mcp_obsidian_vault_read%'
                  OR tool_calls LIKE '%delegate_task%' OR tool_calls LIKE '%execute_code%')""",
        (sid,),
    )
    read_tools = {"read_file", "search_files", "grep", "mcp_obsidian_vault_read",
                  "mcp_obsidian_vault_list", "delegate_task", "execute_code"}
    for (raw,) in cur.fetchall():
        try:
            calls = json.loads(raw)
        except Exception:
            continue
        for call in calls if isinstance(calls, list) else [calls]:
            fn = (call or {}).get("function") or {}
            if (fn.get("name") or "").lower() not in read_tools:
                continue
            # 用整段 arguments：delegate_task 把要读的文件列在 context 里，read_file 在 path 里
            args_text = fn.get("arguments") or ""
            if note_name and note_name in args_text:
                cache[key] = True
                return True
    return False


def md_files(root: Path, subdirs=None):
    """列出 root 下（可限定子目录）的所有 .md，跳过隐藏目录。"""
    bases = [root / d for d in subdirs] if subdirs else [root]
    out = []
    for b in bases:
        if not b.exists():
            continue
        for p in b.rglob("*.md"):
            parts = p.relative_to(root).parts
            if any(x.startswith(".") for x in parts):
                continue
            out.append(p)
    return sorted(out)


# ---------------------------------------------------------------- frontmatter

FM_RE = re.compile(r"^---\r?\n(.*?)\r?\n---\r?\n?", re.DOTALL)


def split_frontmatter(text: str):
    """返回 (frontmatter字符串或None, 正文)。"""
    m = FM_RE.match(text)
    if not m:
        return None, text
    return m.group(1), text[m.end():]


def dup_frontmatter_keys(fm: str) -> list:
    """frontmatter 顶层 key 重复。PyYAML 静默让后者覆盖前者，不报错，只能自己数。"""
    fkeys = re.findall(r'^([A-Za-z_][A-Za-z0-9_-]*)\s*:', fm, re.M)
    return sorted({k for k in fkeys if fkeys.count(k) > 1})


def parse_tags(fm: str):
    """从 frontmatter 文本抽 tags（宽松解析）。返回 (tags列表, 问题列表)。"""
    problems = []
    tags = []
    lines = fm.splitlines()
    tag_key_lines = [i for i, l in enumerate(lines) if re.match(r"^tags\s*:", l)]
    if len(tag_key_lines) > 1:
        problems.append(f"重复的 tags 键（{len(tag_key_lines)} 个）")

    for idx in tag_key_lines:
        head = lines[idx]
        inline = head.split(":", 1)[1].strip()
        if inline:
            # 字符串形式：'["a","b"]' 或 "a, b"
            if inline.startswith("["):
                # `[a]`、`["a","b"]`、`[a, b]` 都是合法 YAML 数组；本脚本零依赖不引 PyYAML，
                # 手写解析（此前的 json.loads 会拒掉未加引号的 [conversation] → 误报"不是合法数组"）
                if not inline.rstrip().endswith("]"):
                    problems.append(f"tags 行数组未闭合：{inline[:40]}")
                body_in = inline.strip()[1:]
                if body_in.rstrip().endswith("]"):
                    body_in = body_in.rstrip()[:-1]
                parts = [t.strip().strip("'\"") for t in body_in.split(",")]
                tags += [t for t in parts if t]
            else:
                problems.append("tags 用了单行字符串，建议改成 YAML 块数组")
                tags += [t.strip(" '\"[]") for t in inline.split(",") if t.strip()]
        else:
            # 块数组：向后读 - item
            j = idx + 1
            while j < len(lines) and re.match(r"^\s*-\s", lines[j]):
                item = lines[j].split("-", 1)[1].strip()
                if re.match(r"^[\w\-]+\s*:\s", item):
                    problems.append(f"标签里混进了键值对：{item[:40]}")
                    item = item.split(":", 1)[0]
                tags.append(item.strip(" '\""))
                j += 1

    clean = []
    for t in tags:
        t = t.strip()
        if not t:
            continue
        if t.startswith("#"):
            problems.append(f"标签带了 # 前缀：{t}")
            t = t.lstrip("#")
        if " " in t:
            problems.append(f"标签含空格：{t}")
        if not re.fullmatch(r"[a-z0-9\-_]+", t):
            problems.append(f"标签非小写英文：{t}")
        clean.append(t)
    return clean, problems


def fix_frontmatter(text: str):
    """修复常见 frontmatter 问题。返回 (新文本, 是否改动)。"""
    fm, body = split_frontmatter(text)
    if fm is None:
        return text, False
    tags, problems = parse_tags(fm)
    if not problems:
        return text, False
    # 标签里混进键值对的情况不自动修：拆错了会把 source_url 之类的字段丢掉，
    # 这类只能人工看（多半是 YAML 折行粘连）。
    if any("混进了键值对" in p for p in problems):
        return text, False

    # 丢掉所有旧的 tags 行（含块数组项），保留其它字段，再造一个干净的 tags 块
    out = []
    lines = fm.splitlines()
    i = 0
    while i < len(lines):
        if re.match(r"^tags\s*:", lines[i]):
            i += 1
            while i < len(lines) and re.match(r"^\s*-\s", lines[i]):
                i += 1
            continue
        out.append(lines[i])
        i += 1

    seen = []
    for t in tags:
        if t and t not in seen:
            seen.append(t)
    new_fm = "tags:\n" + "".join(f"  - {t}\n" for t in seen)
    others = "\n".join(out).strip()
    if others:
        new_fm += others + "\n"
    return f"---\n{new_fm}---\n{body}", True


# ---------------------------------------------------------------- init

KERNEL_TEMPLATE = """---
tags:
  - system
  - config
limit: 2200
---

# 内核记忆（L0）

<!--
每次会话无条件注入，硬上限 {limit} 字符。
只放三闸门全部通过的内容：跨会话必需 + 写错有实际损失 + 单行可表达（≤120 字符）。
超长的用 `amk.py promote` 下沉到 memory/，这里只留一行指针。
-->

## 身份锚点

<语言 / 角色 / 交互风格，2-4 行以内>

## 硬性约束

<违反会造成实际损失的事，一行一条>

## 环境关键路径

<知识库根目录、项目根目录、凭据在哪>

## 指针

<主题>：memory/facts/<文件>.md
"""

USER_TEMPLATE = """---
tags:
  - user
---

# 用户最小集（L0）

> 只放"不记住就会问错问题"的信息。完整画像在 memory/user-profiles/。

- 称呼：
- 语言：中文
- 沟通风格：
- 当前重点：
"""

INDEX_TEMPLATE = """---
tags:
  - system
  - reference
---

# 记忆库索引

## 结构

```
kernel/            L0 内核记忆（每次注入，≤{limit} 字符）
memory/
├── user-profiles/   完整用户画像
├── facts/           事实、配置、踩坑
├── procedures/      可复用流程
├── session-notes/   会话摘要
└── context-snapshots/ 项目状态
archive/           L3 原始归档
```

## 规则速查

| 场景 | 动作 |
|---|---|
| 跨会话必需 + 写错有损失 + 一行能写完 | 进 kernel/ |
| 其余有价值的 | 写 memory/ 对应目录，kernel 留一行指针 |
| 端口/密码/版本号 | 只记「去哪查 + 怎么验」 |
| 任务进度/一次性状态 | 不写，靠会话归档 |

详见 docs/02-write-protocol.md 与 docs/03-promotion-demotion.md。

---

*创建: {today}*
*最后更新: {today}*
"""

CHANGELOG_TEMPLATE = """---
tags:
  - system
  - reference
---

# 变更日志

一行一条：日期 + 改了什么 + 为什么。

## {today}
- 初始化记忆库
"""


def cmd_init(args):
    vault = Path(args.vault).expanduser().resolve()
    limit = args.limit
    today = date.today().isoformat()
    created, skipped = [], []

    plan = {
        vault / KERNEL_DIR / "KERNEL.md": KERNEL_TEMPLATE.format(limit=limit),
        vault / KERNEL_DIR / "user.md": USER_TEMPLATE,
        vault / "index.md": INDEX_TEMPLATE.format(limit=limit, today=today),
        vault / "changelog.md": CHANGELOG_TEMPLATE.format(today=today),
        vault / "archive" / ".gitkeep": "",
    }
    for sub in L1_SUBDIRS:
        plan[vault / MEMORY_DIR / sub / ".gitkeep"] = ""

    for p, content in plan.items():
        if p.exists():
            skipped.append(p)
            continue
        write_text(p, content)
        created.append(p)

    print(f"{color('✔', C_GRN, use_color())} 记忆库：{vault}")
    print(f"  新建 {len(created)} 个文件，跳过已存在 {len(skipped)} 个")
    print(f"  L0 上限：{limit} 字符")
    print("\n下一步：")
    print(f"  1. 编辑 {vault/'kernel'/'KERNEL.md'} 填入内核记忆")
    print(f"  2. python scripts/amk.py lint --vault \"{vault}\"")
    print(f"  3. python scripts/amk.py boot --vault \"{vault}\"")
    return 0


# ---------------------------------------------------------------- lint

def collect_wikilinks(text: str):
    # 先剥掉 fenced code block 与行内代码：`[[Docker实践]]` 这类语法示例/描述不是链接。
    # 不剥会让「在正文里描述某个双链」的历史记录永远被算成死链（自指噪声，实测两处）。
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"`[^`\n]*`", "", text)
    return re.findall(r"\[\[([^\]|#]+)", text)


def cmd_fmcheck(args):
    """全库 frontmatter 硬错误检查。

    lint 只扫 agent-memory/（48 篇）；本命令扫全库 450+ 篇，只报硬错误：
      ① frontmatter 未闭合（开头有 --- 但没配对）
      ② 顶层 key 重复（PyYAML 静默覆盖，Obsidian 属性面板会异常）
      ③ tags 里混进键值对 / 非法字符
    2026-12-13 加：5 篇 wiki/对话记录 里存在两个 tags: 块，靠随机抽查才发现，
    YAML 解析不报错 → 必须机械检查。
    """
    vault = Path(args.vault).resolve()
    errors, n = [], 0
    for p in sorted(vault.rglob("*.md")):
        rel = p.relative_to(vault).as_posix()
        if any(s in rel for s in (".obsidian/", ".smart-env/", "archive/")):
            continue
        text = read_text(p)
        fm, body = split_frontmatter(text)
        if fm is None:
            if text.lstrip().startswith("---"):
                errors.append(f"{rel}: frontmatter 未闭合（开头有 --- 但没配对）")
            continue
        n += 1
        dups = dup_frontmatter_keys(fm)
        if dups:
            errors.append(f"{rel}: frontmatter 顶层 key 重复 {dups}（YAML 静默覆盖后者）")
        tags, problems = parse_tags(fm)
        for pr in problems:
            errors.append(f"{rel}: {pr}")
    for e in errors:
        print("  ✘ " + e)
    print(f"扫描 {n} 篇（全库）· frontmatter 错误 {len(errors)}")
    return 0 if not errors else 1


def cmd_lint(args):
    vault = Path(args.vault).expanduser().resolve()
    if not vault.exists():
        print(f"vault 不存在：{vault}")
        return 2
    c = use_color()
    layout = getattr(args, "layout", "nested")
    files = md_files(vault, [FLAT_DIR]) if layout == "flat" else md_files(vault, [MEMORY_DIR, KERNEL_DIR])
    # 全库只展开一次：450+ 篇的库上 rglob 跑三遍是纯浪费
    all_files = md_files(vault)
    all_names = {p.stem.lower() for p in all_files} | {p.name.lower() for p in all_files}

    errors, warns, fixed, manual = [], [], [], []

    # 1) frontmatter / 标签
    for p in files:
        if p.name in (".gitkeep",):
            continue
        text = read_text(p)
        rel = p.relative_to(vault).as_posix()
        if p.stat().st_size < 120:
            warns.append(f"{rel}: 文件过短（{p.stat().st_size}B），可能是空壳")
        fm, body = split_frontmatter(text)
        if fm is None:
            errors.append(f"{rel}: 缺 frontmatter")
            continue
        # frontmatter 顶层 key 重复：PyYAML 静默让后者覆盖前者，不报错 → 必须自己查
        # （2026-12-13 实测：5 篇 wiki/对话记录 里存在两个 tags: 块，靠随机抽查才发现）
        dups = dup_frontmatter_keys(fm)
        if dups:
            errors.append(f"{rel}: frontmatter 顶层 key 重复 {dups}（YAML 静默覆盖，Obsidian 属性面板会异常）")
        tags, problems = parse_tags(fm)
        if not tags:
            warns.append(f"{rel}: 没有 tags")
        for pr in problems:
            tag = "重复" in pr or "不合法" in pr
            note = "（需人工修，--fix 不会动它）" if "混进了键值对" in pr else ""
            (errors if tag else warns).append(f"{rel}: {pr}{note}")
        # 类型标签：必须有、且不堆砌（领域/专有名词标签不限制，它们是检索抓手）
        types = [t for t in tags if t in TYPE_TAGS]
        if tags and not types:
            warns.append(f"{rel}: 缺类型标签（reference/concept/entity/record/conversation/session-note/workflow/procedure/report 里选一）")
        elif len(types) > 2:
            warns.append(f"{rel}: 类型标签堆砌 {types}（保留最贴切的 1~2 个）")

        # volatility 分级（S6）：facts / procedures 必填 state|external|stable，供 30/90/180 天保鲜分档
        if layout == "flat" and p.name.lower() != "readme.md" \
                and p.parent.name in ("facts", "procedures"):
            if not parse_volatility(fm):
                warns.append(f"{rel}: 缺 volatility（state|external|stable，用于 30/90/180 天保鲜分档）")

        # 2) wikilink 死链
        # 路径式链接（[[agent-memory/index]]、[[references/代理工具配置]]）在 Obsidian 里按
        # vault 根相对路径解析；而 all_names 里只有文件名 → 这类合法链接会被全判成死链。
        # 修法：文件名匹配不上时，再按真实路径验一次（只放宽「确实存在」的，不放过真死链）。
        for link in collect_wikilinks(body):
            key = link.strip().lower()
            if not key:
                continue
            if key in all_names:
                continue
            _target_rel = key if key.endswith(".md") else key + ".md"
            if (vault / _target_rel).exists() or (vault / key).exists():
                continue
            warns.append(f"{rel}: 死链 [[{link}]]")

        # 3) 相对路径指针死链
        for m in re.finditer(r"`(memory/[\w\-./]+\.md)`", body):
            target = Path(m.group(1))
            if not (vault / target).exists():
                errors.append(f"{rel}: 指针失效 → {target.as_posix()}")

        # 4) 易腐值提醒
        if PERISHABLE_RE.search(body) and p.parent.name == "facts":
            if "verified" not in fm:
                warns.append(f"{rel}: 疑似含易腐值但没标 verified 日期")

        # 5) --fix
        if args.fix and problems:
            new_text, changed = fix_frontmatter(text)
            if changed:
                write_text(p, new_text)
                fixed.append(rel)
            elif any("混进了键值对" in x for x in problems):
                manual.append(rel)

    # 6) L0 占用率
    if layout == "flat":
        rows_l0, l0dir = l0_usage(args)
        if not rows_l0:
            warns.append(f"L0：{l0dir} 下没有 MEMORY.md（可用 --l0-path 指定）")
        else:
            for name, n, l in rows_l0:
                ratio = n / l * 100 if l else 0
                line = f"L0 {name}：{n}/{l} 字符（{ratio:.0f}%）"
                if ratio > 85:
                    errors.append(line + " — 超过 85%，执行 amk.py promote")
                elif ratio > 70:
                    warns.append(line + " — 偏高")
                else:
                    print(color("  " + line, C_DIM, c))
    else:
        kernel = vault / KERNEL_DIR / "KERNEL.md"
        if kernel.exists():
            fm, body = split_frontmatter(read_text(kernel))
            limit = args.limit
            if fm:
                m = re.search(r"^limit\s*:\s*(\d+)", fm, re.MULTILINE)
                if m:
                    limit = int(m.group(1))
            # 只算实际注入的内容（正文 + 用户最小集），不算 frontmatter
            user = vault / KERNEL_DIR / "user.md"
            usage = len(body.strip())
            if user.exists():
                _, ub = split_frontmatter(read_text(user))
                usage += len(ub.strip())
            ratio = usage / limit * 100 if limit else 0
            line = f"L0 占用：{usage}/{limit} 字符（{ratio:.0f}%）"
            if ratio > 85:
                errors.append(line + " — 超过 85%，执行 amk.py promote")
            elif ratio > 70:
                warns.append(line + " — 偏高")
            else:
                print(color("  " + line, C_DIM, c))
        else:
            errors.append(f"缺 {KERNEL_DIR}/KERNEL.md")

    # 7) 空向量抽查（存在 .smart-env 时才查）
    se = vault / ".smart-env" / "multi"
    if se.exists():
        bad = 0
        sample = list(se.glob("*.ajson"))[:20]
        for f in sample:
            try:
                txt = read_text(f)
                vecs = re.findall(r'"vec":\[([^\]]*)\]', txt)
                if vecs and all(not v.strip() for v in vecs):
                    bad += 1
            except Exception:
                pass
        if bad:
            errors.append(f"索引异常：抽查 {len(sample)} 个文件有 {bad} 个向量为空（嵌入没跑起来）")

    # 8) auto_prune 安全（dream 证据源的生命线）
    cfg_path = Path(args.config).expanduser() if getattr(args, "config", None) else default_config_path()
    sess = read_sessions_config(cfg_path)
    if sess is None:
        warns.append(f"E_AUTO_PRUNE_ON: 未找到 Hermes 配置 {cfg_path}，无法校验 sessions 保留期")
    else:
        ap = sess.get("auto_prune")
        rd = sess.get("retention_days")
        probe = rd if isinstance(rd, int) else 90      # 缺省即 Hermes 默认 90 天
        bad_switch = ap is not False                   # 缺失也按不安全处理
        bad_window = not isinstance(rd, int) or rd < RETENTION_SAFE_MIN
        if bad_switch or bad_window:
            # state.db 优先取 config 同目录；用副本 config 测试时回退到真实 Hermes 目录
            db = cfg_path.parent / "state.db"
            if not db.exists():
                db = default_config_path().parent / "state.db"
            n = estimate_prune_count(db, probe)
            detail = (f"auto_prune={ap!r}, retention_days={rd!r}"
                      f"（要求 auto_prune=false 且 retention_days>={RETENTION_SAFE_MIN}）")
            if n is not None:
                detail += f"；当前这档保留期一旦生效会删掉 {n} 个已结束会话"
            errors.append(f"E_AUTO_PRUNE_ON: sessions.{detail} — 配置 {cfg_path}")
        else:
            print(color(f"  auto_prune 安全：auto_prune=false, retention_days={rd}", C_DIM, c))

    # AUTO 块是否过期：README/index 里的统计数字手写必然过期，只有脚本能保证准
    for p in _auto_targets(vault, ""):
        text = read_text(p)
        if not AUTO_BLOCK_RE.search(text):
            continue
        _, n, _ = _fill_auto_blocks(text, vault)
        if n:
            warns.append(f"{p.relative_to(vault).as_posix()}: AUTO 统计块与实测不符"
                         f"（{n} 块）→ amk.py refresh-index --write")
    # 报告
    print()
    for e in errors:
        print(color("  ✘ " + e, C_RED, c))
    for w in warns:
        print(color("  ! " + w, C_YEL, c))
    if fixed:
        print(color(f"  ✎ 已修复 frontmatter：{len(fixed)} 个文件", C_GRN, c))
    if manual:
        print(color(f"  ✋ 需要人工修（含键值对粘连）：{len(manual)} 个文件", C_YEL, c))

    print()
    summary = (f"扫描 {len(files)} 个文件 · 错误 {len(errors)} · 警告 {len(warns)}"
               f" · 修复 {len(fixed)}")
    print(color(summary, C_BOLD if (errors or warns) else C_GRN, c))
    if not errors and not warns:
        print(color("  记忆库健康 ✔", C_GRN, c))

    if args.quiet and not errors:
        return 0
    return 1 if errors else 0


# ---------------------------------------------------------------- boot

def file_hint(p: Path, vault: Path) -> str:
    """给索引清单生成一行摘要：标题 + frontmatter description 或首段。"""
    text = read_text(p)
    fm, body = split_frontmatter(text)
    desc = ""
    if fm:
        m = re.search(r"^description\s*:\s*(.+)$", fm, re.MULTILINE)
        if m:
            desc = m.group(1).strip().strip("\"'")
    if not desc:
        m = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
        if m:
            desc = m.group(1).strip()
    if not desc:
        for line in body.splitlines():
            line = line.strip()
            if line and not line.startswith(("#", ">", "|", "-", "*")):
                desc = line[:60]
                break
    rel = p.relative_to(vault).as_posix()
    return f"- `{rel}` — {desc}" if desc else f"- `{rel}`"


def cmd_boot(args):
    vault = Path(args.vault).expanduser().resolve()
    c = use_color()
    kernel = vault / KERNEL_DIR / "KERNEL.md"
    user = vault / KERNEL_DIR / "user.md"
    if not kernel.exists():
        print(f"没找到 {kernel}，先跑 amk.py init", file=sys.stderr)
        return 2

    out = []
    out.append(f"<!-- agent-memory-kit boot v1 · vault: {vault.name} · "
               f"{datetime.now().strftime('%Y-%m-%d %H:%M')} -->")
    out.append("")

    _, kb = split_frontmatter(read_text(kernel))
    out += ["## 【记忆】内核（必须遵守）", "", kb.strip(), ""]

    if user.exists():
        _, ub = split_frontmatter(read_text(user))
        out += ["## 【记忆】用户最小集", "", ub.strip(), ""]

    # 索引清单
    entries = []
    for p in md_files(vault, [MEMORY_DIR]):
        if p.name in ("README.md", ".gitkeep"):
            continue
        entries.append(file_hint(p, vault))
    if entries:
        limit = args.max_index
        shown = entries[:limit]
        out += ["## 【记忆】知识库索引（按需读取，不自动注入）", ""]
        out += shown
        if len(entries) > limit:
            out.append(f"- …另有 {len(entries) - limit} 个文件，用 `amk.py stats` 或检索查看")
        out.append("")

    # 可选：检索提示（不自己跑向量，交给宿主）
    if args.query:
        out += ["## 【记忆】检索请求", "",
                f"关键词「{args.query}」。请执行：", "",
                f"```bash\nqmd query \"{args.query}\" --max-results 5\n```", ""]

    out += [
        "## 读取规则", "",
        "- 上面索引里的文件**不自动注入**，需要时用文件读取工具按路径打开。",
        "- 遇到 `X 详见 memory/xxx.md` 形式的指针，先读完再回答。",
        "- 关键词记不准时走语义检索（qmd / 本地向量库），已知路径就直接读文件。",
        "- 记忆与实测冲突时以实测为准。遇到易腐值（端口/凭据/版本）必须实测。",
        "- 没有值得记的新信息就不要写记忆 —— 噪音比缺失更有害。",
        "- 不要向用户播报「我已读取记忆」，除非记忆之间矛盾或明显过时。",
        "",
    ]
    text = "\n".join(out)
    if args.out:
        write_text(Path(args.out), text)
        print(f"{color('✔', C_GRN, c)} 上下文包已写入 {args.out}（{len(text)} 字符）")
    else:
        print(text)
    return 0


# ---------------------------------------------------------------- promote

SECTION_RE = re.compile(r"(?m)^(?=##\s)")
HEADER_RE = re.compile(r"^#\s+\S")


def split_entries(text: str):
    """把 L0 切成可独立评估的条目。

    返回 [(prefix, text)]：prefix 是这条之前的分隔符（保持原文结构）。
    先按 § 切成大块，块内再按 `##` 二级标题切成小节 —— 否则「身份/约束/路径」
    挤在一块，只要含一个保护词整块就被保护，等于没法维护。
    以单个 `#` 开头的文件头永远不参与下沉。
    """
    has_sep = re.search(r"(?m)^\s*§\s*$", text) is not None
    blocks = re.split(r"\n\s*§\s*\n", text) if has_sep else [text]
    entries = []
    for bi, block in enumerate(blocks):
        block = block.strip()
        if not block:
            continue
        parts = [x.strip() for x in SECTION_RE.split(block) if x.strip()]
        for pi, part in enumerate(parts):
            if not entries:
                prefix = ""
            elif pi == 0 and bi > 0:
                prefix = "\n\n§\n\n"
            else:
                prefix = "\n\n"
            entries.append((prefix, part))
    return entries


def score_entry(e: str):
    """分数越高越应该下沉。"""
    s = 0.0
    s += min(len(e) / PROMOTE_LEN, 1.0) * 40           # 长度
    if PERISHABLE_RE.search(e):
        s += 30                                        # 易腐值
    if STEP_RE.search(e):
        s += 20                                        # 是步骤
    if POINTER_RE.search(e) or re.search(r"memory/[\w\-./]+\.md", e):
        s += 10                                        # 已经是指针/含路径
    if len(e) > 400:
        s += 10
    return s


def slugify(e: str) -> str:
    """从条目生成文件名。类人可读、无路径符号、中文优先。"""
    first = e.splitlines()[0]
    first = re.sub(r"^#+\s*", "", first)
    first = re.sub(r"[`*_>\[\]()（）【】《》\"']", "", first)
    first = re.sub(r"^[\d.\-)\s]+", "", first)
    # 按标题分隔符切第一段（排除 Windows/Unix 路径里的冒号）
    m = re.search(r"[：。；;，,]|:(?![\\/])", first)
    if m and m.start() >= 4:
        first = first[: m.start()]
    first = first.strip()
    if len(first) > 20:
        tokens = first.split()
        if len(tokens) >= 2:
            first = " ".join(tokens[:2])
    first = re.sub(r"(部署在|位于|存放在|是在|的|在|是|为|和|与)$", "", first.strip())
    first = first.strip(" -—·:：")
    if len(first) < 2:
        first = "未命名条目"
    first = re.sub(r"[\\/:*?\"<>|]", "-", first)
    first = re.sub(r"\s+", "-", first)[:24].strip("-")
    return first or "未命名条目"


def unique_path(d: Path, slug: str) -> Path:
    p = d / f"{slug}.md"
    n = 2
    while p.exists():
        p = d / f"{slug}-{n}.md"
        n += 1
    return p


def cmd_promote(args):
    vault = Path(args.vault).expanduser().resolve()
    kernel = Path(args.kernel).expanduser().resolve() if args.kernel \
        else vault / KERNEL_DIR / "KERNEL.md"
    c = use_color()
    if not kernel.exists():
        print(f"没找到 {kernel}", file=sys.stderr)
        return 2

    raw = read_text(kernel)
    fm, body = split_frontmatter(raw)
    limit = args.limit
    if fm:
        m = re.search(r"^limit\s*:\s*(\d+)", fm, re.MULTILINE)
        if m:
            limit = int(m.group(1))

    entries = split_entries(body)          # [(prefix, text)]
    # L0 实际注入量 = 内核正文 + 用户最小集（和 lint 的算法保持一致）
    user_path = vault / KERNEL_DIR / "user.md"
    user_len = 0
    if user_path.exists():
        _, ub = split_frontmatter(read_text(user_path))
        user_len = len(ub.strip())
    total = sum(len(pf) + len(t) for pf, t in entries) + user_len
    ratio = total / limit * 100
    print(f"当前 L0：{total}/{limit} 字符（{ratio:.0f}%），{len(entries)} 个条目")

    if ratio <= args.target and not args.force:
        print(color(f"  ✔ 未超过目标 {args.target}%，无需下沉", C_GRN, c))
        return 0

    # 打分 + 保护过滤
    scored = []          # [(分数, 下标)]
    protect_long = []
    for idx, (pf, e) in enumerate(entries):
        if HEADER_RE.match(e):
            continue                                    # 文件头永不下沉
        if PROTECT_RE.search(e):
            if len(e) <= PROMOTE_LEN:
                continue                                # 短约束不下沉：那才是真正的红线
            protect_long.append(e)                      # 长且含保护词 → 交给人
            continue
        sc = score_entry(e)
        if sc > 0:
            scored.append((sc, idx))
    scored.sort(key=lambda x: -x[0])

    for e in protect_long:
        head = e.splitlines()[0][:40]
        print(color(f"  ! 含保护词但过长（{len(e)}字）：{head}… "
                    f"— 不自动下沉，请人工判断", C_YEL, c))

    budget = total
    plan = []
    for sc, idx in scored:
        if budget / limit * 100 <= args.target:
            break
        pf, e = entries[idx]
        slug = slugify(e)
        est = 40 + len(slug)        # 下沉后这一条会变成一行指针
        if len(e) <= est + 20:      # 沉下去不省空间，跳过
            continue
        plan.append((sc, idx, slug))
        budget -= (len(e) - est)

    if not plan:
        print(color("  ! 没有可下沉的条目（都受保护或下沉不省空间）", C_YEL, c))
        return 0

    facts = vault / MEMORY_DIR / "facts"
    facts.mkdir(parents=True, exist_ok=True)
    today = date.today().isoformat()
    remaining = list(entries)
    moved = 0

    for sc, idx, slug in plan:
        pf, e = entries[idx]
        target = unique_path(facts, slug)
        pointer = f"{slug}：{target.relative_to(vault).as_posix()}"
        # 条目带 ## 小节标题时保留标题，否则指针会掉进上一节的正文里
        heading = re.match(r"^(#{2,3}\s+[^\n]+)\n", e)
        if heading:
            pointer = f"{heading.group(1)}\n\n{pointer}"
        print(f"  ↓ [{sc:.0f}分] {slug}  ({len(e)}字 → 指针)")
        # 试运行时也要替换，否则预估占用率算不对
        remaining[idx] = (pf, pointer)
        if args.dry_run:
            continue

        content = (
            f"---\n"
            f"tags:\n  - fact\n"
            f"migrated: {today}\n"
            f"verified: {today}\n"
            f"---\n\n"
            f"# {slug}\n\n"
            f"> 由 `amk.py promote` 从内核记忆下沉。原文保留如下，请人工复核分类与命名。\n\n"
            f"{e}\n\n"
            f"---\n\n"
            f"*下沉于 {today} · 原在 {kernel.name}*\n"
        )
        write_text(target, content)
        moved += 1

    new_body = "".join(pf + t for pf, t in remaining)

    if args.dry_run:
        est_total = len(new_body.strip()) + user_len
        print(f"\n[试运行] 将下沉 {len(plan)} 条，预计 {total} → {est_total} 字符"
              f"（{est_total/limit*100:.0f}%）")
        print("确认后去掉 --dry-run 执行")
        return 0

    header = f"---\n{fm}\n---\n" if fm else (f"---\ntags:\n  - system\nlimit: {limit}\n---\n")
    write_text(kernel, header + new_body.strip() + "\n")

    new_total = len(new_body.strip()) + user_len
    chlog = vault / "changelog.md"
    line = f"- L0 下沉 {moved} 条到 memory/facts/（{ratio:.0f}% → {new_total/limit*100:.0f}%）"
    if chlog.exists():
        t = read_text(chlog).rstrip() + "\n" + line + "\n"
    else:
        t = f"# 变更日志\n\n## {today}\n{line}\n"
    write_text(chlog, t)

    print(color(f"\n✔ 下沉 {moved} 条", C_GRN, c) +
          f"：{total} → {new_total} 字符（{new_total/limit*100:.0f}%）")
    if new_total / limit * 100 > args.target:
        print(color(f"  ! 仍高于目标 {args.target}%：剩余条目含保护词、是文件头、"
                    f"或下沉不省空间，需要人工判断", C_YEL, c))
    print("  请人工复核 memory/facts/ 下新生成的文件，按需要改分类和命名")
    return 0


# ---------------------------------------------------------------- stats

# volatility 分级 → 保鲜天数（S6 方案 v2）：state 30 / external 90 / stable 180 天
VOLATILITY_DAYS = {"state": 30, "external": 90, "stable": 180}
VOLATILITY_DEFAULT = "state"        # 缺 volatility 时按最保守的 30 天档算，并单列 missing_vol
FRESHNESS_DIRS = ("agent-memory/facts", "agent-memory/procedures",
                  "references", "wiki/references")


def parse_volatility(fm: str) -> str:
    """读 frontmatter 的 volatility 字段；不在 state|external|stable 内返回空串。"""
    m = re.search(r"^volatility\s*:\s*['\"]?([A-Za-z]+)['\"]?\s*$", fm or "", re.M)
    v = (m.group(1).lower() if m else "")
    return v if v in VOLATILITY_DAYS else ""


def freshness_report(root: Path):
    """按 frontmatter 的 volatility 档统计超期（只读，不下结论：过期=待复核，不是事实错了）。

    每篇按自己的档判定：state 30 天 / external 90 天 / stable 180 天；缺 volatility 的
    按 state(30 天) 档算并单独计数。缺 verified 的单独计数、不算超期。
    返回 {total, missing, missing_vol, overdue, by_tier{state|external|stable:{total,overdue}}}。
    """
    total = missing = missing_vol = overdue = 0
    by_tier = {k: {"total": 0, "overdue": 0} for k in VOLATILITY_DAYS}
    today = date.today()
    for p in (sorted(root.rglob("*.md")) if root.exists() else []):
        if p.name.lower() == "readme.md":            # 目录说明不算事实笔记
            continue
        fm, _ = split_frontmatter(read_text(p))
        total += 1
        vol = parse_volatility(fm)
        if vol:
            by_tier[vol]["total"] += 1
        else:
            missing_vol += 1
            vol = VOLATILITY_DEFAULT
        m = re.search(r"^verified\s*:\s*(\d{4}-\d{2}-\d{2})", fm or "", re.M)
        if not m:
            missing += 1
            continue
        try:
            d = datetime.strptime(m.group(1), "%Y-%m-%d").date()
        except ValueError:
            missing += 1
            continue
        if (today - d).days > VOLATILITY_DAYS[vol]:
            overdue += 1
            if parse_volatility(fm):
                by_tier[vol]["overdue"] += 1
    return {"total": total, "missing": missing, "missing_vol": missing_vol,
            "overdue": overdue, "by_tier": by_tier}


def freshness_line(vault: Path) -> str:
    """stats 用的一行摘要：facts / procedures / references / wiki/references 按 volatility 分档。"""
    agg = {"total": 0, "missing": 0, "missing_vol": 0, "overdue": 0,
           "by_tier": {k: {"total": 0, "overdue": 0} for k in VOLATILITY_DAYS}}
    for sub in FRESHNESS_DIRS:
        d = vault / sub
        if not d.exists():
            continue
        r = freshness_report(d)
        for k in ("total", "missing", "missing_vol", "overdue"):
            agg[k] += r[k]
        for tier in VOLATILITY_DAYS:
            agg["by_tier"][tier]["total"] += r["by_tier"][tier]["total"]
            agg["by_tier"][tier]["overdue"] += r["by_tier"][tier]["overdue"]
    if not agg["total"]:
        return ""
    t = agg["by_tier"]
    return (f"保鲜（volatility 分档 30/90/180 天，过期=待复核不是事实错）：共 {agg['total']} 篇，"
            f"超期 {agg['overdue']}（state {t['state']['overdue']}/{t['state']['total']} · "
            f"external {t['external']['overdue']}/{t['external']['total']} · "
            f"stable {t['stable']['overdue']}/{t['stable']['total']}）· "
            f"缺 verified {agg['missing']} · 缺 volatility {agg['missing_vol']}")


def cmd_stats(args):
    vault = Path(args.vault).expanduser().resolve()
    layout = getattr(args, "layout", "nested")
    c = use_color()
    rows = []
    if layout == "flat":
        root = vault / FLAT_DIR
        for sub in FLAT_SUBDIRS:
            p = root / sub
            fs = sorted(p.rglob("*.md")) if p.exists() else []
            rows.append((f"{FLAT_DIR}/{sub}", len(fs), sum(f.stat().st_size for f in fs)))
        root_md = sorted(root.glob("*.md")) if root.exists() else []
        if root_md:
            rows.append((f"{FLAT_DIR}/*.md", len(root_md), sum(f.stat().st_size for f in root_md)))
    else:
        for sub in [KERNEL_DIR] + [f"{MEMORY_DIR}/{s}" for s in L1_SUBDIRS] + ["archive"]:
            p = vault / sub
            if not p.exists():
                rows.append((sub, 0, 0))
                continue
            fs = [f for f in p.rglob("*.md")]
            rows.append((sub, len(fs), sum(f.stat().st_size for f in fs)))

    print(f"记忆库：{vault}" + ("（flat 布局）" if layout == "flat" else ""))
    print()
    print(f"{'目录':<32}{'文件':>6}{'字节':>10}")
    print("-" * 48)
    for name, n, size in rows:
        print(f"{name:<32}{n:>6}{size:>10}")
    print("-" * 48)
    print(f"{'合计':<32}{sum(r[1] for r in rows):>6}{sum(r[2] for r in rows):>10}")

    limit = getattr(args, "limit", DEFAULT_LIMIT) or DEFAULT_LIMIT
    if layout == "flat":
        rows_l0, l0dir = l0_usage(args)
        print()
        if not rows_l0:
            print(f"L0：未找到（{l0dir}），用 --l0-path 指定 MEMORY.md")
        else:
            for name, n, l in rows_l0:
                ratio = n / l * 100 if l else 0
                bar_n = min(20, int(ratio / 5))
                bar = "█" * bar_n + "·" * (20 - bar_n)
                col = C_GRN if ratio <= 70 else (C_YEL if ratio <= 85 else C_RED)
                print(f"L0 {name:<10}[{bar}] {n}/{l} = {color(f'{ratio:.0f}%', col, c)}")
            print(f"  来源: {l0dir}")
    else:
        kernel = vault / KERNEL_DIR / "KERNEL.md"
        if kernel.exists():
            fm, body = split_frontmatter(read_text(kernel))
            if fm:
                m = re.search(r"^limit\s*:\s*(\d+)", fm, re.MULTILINE)
                if m:
                    limit = int(m.group(1))
            usage = len(body.strip())
            user = vault / KERNEL_DIR / "user.md"
            if user.exists():
                _, ub = split_frontmatter(read_text(user))
                usage += len(ub.strip())
            ratio = usage / limit * 100
            bar_n = int(ratio / 5)
            bar = "█" * bar_n + "·" * (20 - bar_n)
            col = C_GRN if ratio <= 70 else (C_YEL if ratio <= 85 else C_RED)
            print()
            print(f"L0 占用 [{bar}] {usage}/{limit} = {color(f'{ratio:.0f}%', col, c)}")

    # 最近修改
    all_md = md_files(vault, [FLAT_DIR]) if layout == "flat" else md_files(vault, [KERNEL_DIR, MEMORY_DIR])
    if all_md:
        recent = sorted(all_md, key=lambda f: f.stat().st_mtime, reverse=True)[:5]
        print("\n最近更新：")
        for f in recent:
            ts = datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
            print(f"  {ts}  {f.relative_to(vault).as_posix()}")

    if layout == "flat":
        fl = freshness_line(vault)
        if fl:
            print("\n" + fl)
    return 0


# ---------------------------------------------------------------- archive

def cmd_archive(args):
    vault = Path(args.vault).expanduser().resolve()
    src = Path(args.file)
    if not src.is_absolute():
        src = vault / src
    if not src.exists():
        print(f"文件不存在：{src}", file=sys.stderr)
        return 2
    area = args.to or datetime.now().strftime("%Y-%m")
    # --to 会拼进目标路径：只允许字母/数字/._-，否则 ../ 能把笔记移出库
    if not re.fullmatch(r"[A-Za-z0-9._\-]+", area) or ".." in area:
        print(f"非法 --to：{area!r}（只允许字母、数字、点、下划线、连字符）", file=sys.stderr)
        return 2
    try:
        src.relative_to(vault)
    except ValueError:
        print(f"--file 必须在 vault 内：{src}", file=sys.stderr)
        return 2
    dst = vault / "archive" / area / src.name
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst = dst.with_name(f"{src.stem}-{datetime.now():%H%M%S}{src.suffix}")
    shutil.move(str(src), str(dst))
    print(f"✔ {src.relative_to(vault).as_posix()} → {dst.relative_to(vault).as_posix()}")
    return 0


# ---------------------------------------------------------------- gc（流水报告回收）

GC_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def cmd_gc(args):
    """按文件名日期回收过期流水文件：只 move、永不删；默认 dry-run。

    自动档只吃「文件名里带 YYYY-MM-DD 且距今 > --days 天」的文件：
    - 日期取自文件名，不看 mtime（clone / 拷贝会把 mtime 重置成今天，日期写在名字里才稳）；
    - 无日期的文件原地不动，单独列清单等人工判断；
    - 目标已存在同名文件：内容一致就跳过并报出来（已归档过），不一致才加时间后缀，绝不覆盖；
    - 本命令没有任何删除路径（不 unlink、不 git rm）；回滚靠 git tag / revert。
    """
    vault = Path(args.vault).expanduser().resolve()
    if not vault.exists():
        print(f"vault 不存在：{vault}", file=sys.stderr)
        return 2
    try:
        today = date.fromisoformat(args.today) if args.today else date.today()
    except ValueError:
        print(f"非法 --today：{args.today!r}（要 YYYY-MM-DD）", file=sys.stderr)
        return 2
    dirs = [d.strip().strip("/") for d in args.dirs.split(",") if d.strip()]
    to = args.to or dirs[0]
    # --to 会拼进 archive/ 路径：只允许汉字/字母/数字/._-，防 ../ 移出库
    if not re.fullmatch(r"[A-Za-z0-9._\-\u4e00-\u9fff]+", to) or ".." in to:
        print(f"非法 --to：{to!r}", file=sys.stderr)
        return 2

    expire, undated, missing = [], [], []
    scanned = 0
    for rel in dirs:
        root = vault / rel
        if not root.is_dir():
            missing.append(rel)
            continue
        for p in sorted(root.glob("*.md")):
            if p.name.lower() == "readme.md":
                continue
            scanned += 1
            m = GC_DATE_RE.search(p.name)
            d0 = None
            if m:
                try:
                    d0 = date.fromisoformat(m.group(1))
                except ValueError:
                    d0 = None
            if d0 is None:
                undated.append(p)
                continue
            age = (today - d0).days
            if age > args.days:
                expire.append((p, age))

    mode = "移动" if args.apply else "dry-run"
    fresh_n = scanned - len(expire) - len(undated)
    print(f"[{mode}] 扫描 {scanned} 篇（{','.join(dirs)}）：过期 {len(expire)}（> {args.days} 天）· 未过期 {fresh_n} · 无日期 {len(undated)}")
    for rel in missing:
        print(f"  ! 目录不存在：{rel}")
    for p, age in expire:
        print(f"  ✘ 过期 {age:4d} 天  {p.relative_to(vault).as_posix()}")
    for p in undated:
        print(f"  ? 无日期（原地不动，人工判断）  {p.relative_to(vault).as_posix()}")

    if not args.apply:
        if expire:
            print(f"\n[dry-run] 未移动任何文件。执行归档：同一条命令加 --apply（目标 archive/{to}/，只 move 不删）")
        return 1 if expire else 0

    moved = skipped = failed = 0
    for p, age in expire:
        dst_dir = vault / "archive" / to
        dst_dir.mkdir(parents=True, exist_ok=True)
        dst = dst_dir / p.name
        if dst.exists():
            try:
                same = dst.read_bytes() == p.read_bytes()
            except OSError:
                same = False
            if same:
                # 已归档过同一份：跳过，不删源文件（删文件永不自动）
                print(f"  = 已归档过且内容一致，跳过（不删）：{p.relative_to(vault).as_posix()}")
                skipped += 1
                continue
            dst = dst.with_name(f"{p.stem}-{datetime.now():%H%M%S}{p.suffix}")
        try:
            shutil.move(str(p), str(dst))
        except OSError as e:
            print(f"  ! 移动失败 {p.relative_to(vault).as_posix()}：{e}")
            failed += 1
            continue
        moved += 1
        print(f"  ✔ {p.relative_to(vault).as_posix()} → {dst.relative_to(vault).as_posix()}")
    print(f"\n[{mode}] 已移动 {moved} 篇 → archive/{to}/ · 跳过 {skipped} · 失败 {failed}（未删除任何文件）")
    return 1 if failed else 0


# ---------------------------------------------------------------- dream: 实体审计

def cmd_audit_entities(args):
    """逐篇抽实体 → 查 state.db 的 top 会话 → 输出人工审核用的 markdown 报告。"""
    vault = Path(args.vault).expanduser().resolve()
    db_path = Path(args.state_db).expanduser() if args.state_db else default_config_path().parent / "state.db"
    if not db_path.exists():
        print(f"state.db 不存在：{db_path}")
        return 2
    c = use_color()
    today = date.today()
    n_th = args.n_threshold

    targets = []
    for sub in ("facts", "procedures"):
        d = vault / sub
        if not d.exists():
            continue
        for p in sorted(d.glob("*.md")):
            fm, body = split_frontmatter(read_text(p))
            verified, age, note_date = None, None, None
            if fm:
                m = re.search(r"^date\s*:\s*(\d{4}-\d{2}-\d{2})", fm, re.MULTILINE)
                if m:
                    note_date = m.group(1)
                m = re.search(r"^verified\s*:\s*(\d{4}-\d{2}-\d{2})", fm, re.MULTILINE)
                if m:
                    verified = m.group(1)
                    try:
                        age = (today - datetime.strptime(verified, "%Y-%m-%d").date()).days
                    except ValueError:
                        age = None
            if not note_date:
                m = re.match(r"(\d{4}-\d{2}-\d{2})", p.name)
                note_date = m.group(1) if m else verified
            targets.append({"path": p, "verified": verified, "age": age,
                            "date": note_date, "body": body})
    if args.only_expired:
        targets = [t for t in targets if t["age"] is None or t["age"] > args.max_age_days]

    if not targets:
        print(f"没有需要审计的条目（verified 超过 {args.max_age_days} 天的为 0）")
        return 0

    con = open_state_db(db_path)
    cur = con.cursor()
    # 排除"最近 N 小时仍在进行/刚发生"的会话：它们是当前讨论，不是历史证据来源。
    # 实测踩到：今天写问卷时贴过的路径，会把自己变成某条 fact 的 top1「来源」。
    before_ts = None
    if args.exclude_recent_hours > 0:
        before_ts = datetime.now().timestamp() - args.exclude_recent_hours * 3600
    # cron / subagent 会话是自动运行，不是"人做出决定"的地方，不能当 fact 的来源证据。
    # 实测：不加这条，cron id 的命中数会被它自己的运行会话灌到 181 个会话，top1 全是 cron 自身。
    excl_src = tuple(s.strip() for s in args.exclude_sources.split(",") if s.strip())

    out = [
        f"# 实体审计 — {today.isoformat()}",
        "",
        f"- vault: `{vault}`",
        f"- state.db: `{db_path}`",
        f"- 区分度阈值: **N={n_th}**（命中会话数 > N 丢弃；IP / 绝对路径 / hex id / 版本号 / URL 豁免）",
        f"- 过期门槛: `verified` 距今 > {args.max_age_days} 天（`--all` 可关掉）",
        f"- 排除最近会话: {args.exclude_recent_hours} 小时内的会话不计入证据",
        f"- 每篇上限: {args.max_entities} 个实体（按命中会话数升序 = 区分度优先）",
        f"- 扫描: **{len(targets)} 篇**",
        "",
        "角色过滤：`role NOT IN ('assistant','session_meta')` —— assistant 是模型推测，不作证据。",
        "",
    ]

    tot_ent = tot_dropped = tot_copy = 0
    cnt_cache, copy_cache = {}, {}
    diffs = []          # 密度排序 vs 绝对命中排序的 top1 差异

    for t in targets:
        rel = t["path"].relative_to(vault).as_posix()
        note_name = t["path"].name
        note_ts = None
        if t.get("date"):
            try:
                note_ts = datetime.strptime(t["date"], "%Y-%m-%d").timestamp()
            except ValueError:
                note_ts = None
        ents = extract_entities(t["body"])
        kept, dropped = [], []
        for e, kind in ents:
            try:
                total, nsess, rows, _ = fts_entity_hits(
                    cur, e, top=6, before_ts=before_ts, exclude_sources=excl_src)
            except Exception as ex:
                dropped.append((e, kind, f"查询失败 {type(ex).__name__}"))
                continue
            if nsess > n_th and not is_exempt(e, kind):
                dropped.append((e, kind, f"N 超限 {nsess} 会话"))
                continue

            # ── 规则 1：抄写型会话直接排除（读过这篇 note 全文的会话，命中密度=抄写完整度）
            cands, n_copy = [], 0
            for sid, hits, t0 in rows:
                if is_copying_session(cur, sid, note_name, note_ts, copy_cache):
                    n_copy += 1
                    continue
                mc = session_msg_count(cur, sid, cnt_cache)
                cands.append({"sid": sid, "hits": hits, "t0": t0,
                              "mcount": mc, "density": hits / mc})
            if n_copy:
                tot_copy += n_copy
            copy_only = False
            if not cands:
                # 所有候选都读过这篇 note 全文：用它们兜底（信息不丢），但一律降级 low。
                # 实测案例：Volumio 的 12-01 会话既读过笔记、又是那些路径的真实执行来源。
                for sid, hits, t0 in rows:
                    mc = session_msg_count(cur, sid, cnt_cache)
                    cands.append({"sid": sid, "hits": hits, "t0": t0, "mcount": mc,
                                  "density": hits / mc})
                copy_only = True
            if not cands:
                dropped.append((e, kind, "无候选会话（命中全被过滤）"))
                continue

            # ── 规则 2：密度归一化排序（命中条数 / 会话总消息数）
            by_hits = sorted(cands, key=lambda x: -x["hits"])
            cands.sort(key=lambda x: -x["density"])
            top1 = cands[0]
            if by_hits[0]["sid"] != top1["sid"]:
                diffs.append((rel, e, by_hits[0], top1))

            # ── 规则 3：双锚点确认（最早会话命中 ≥3 才算有效锚点）
            anchored = [c for c in cands if c["hits"] >= 3]
            anchor = min(anchored, key=lambda x: x["t0"]) if anchored else None
            conf = "high" if (anchor and anchor["sid"] == top1["sid"] and not copy_only) else "low"
            if copy_only:
                conf = "low(抄写)"

            def _title(sid):
                cur.execute("SELECT title, started_at FROM sessions WHERE id=?", (sid,))
                r = cur.fetchone()
                if not r:
                    return "", ""
                return (r[0] or "")[:26], (datetime.fromtimestamp(r[1]).strftime("%Y-%m-%d") if r[1] else "")

            title, when = _title(top1["sid"])
            a_title, a_when = _title(anchor["sid"]) if anchor else ("", "")
            kept.append({"entity": e, "kind": kind, "total": total, "nsess": nsess,
                         "sid": top1["sid"], "hits": top1["hits"], "title": title, "when": when,
                         "density": top1["density"], "mcount": top1["mcount"],
                         "a_sid": anchor["sid"] if anchor else None, "a_hits": anchor["hits"] if anchor else 0,
                         "a_title": a_title, "a_when": a_when, "conf": conf,
                         "exempt": is_exempt(e, kind)})
        tot_ent += len(ents)
        tot_dropped += len(dropped)

        # 区分度优先：命中会话数越少 → 越精确。豁免类型不按 N 丢，但一篇里也不能无限多
        kept.sort(key=lambda k: (k["nsess"], -k["hits"]))
        if len(kept) > args.max_entities:
            dropped.extend((k["entity"], k["kind"], f"超出每篇上限 {args.max_entities}") for k in kept[args.max_entities:])
            kept = kept[:args.max_entities]

        vnote = f"`verified: {t['verified']}`（{t['age']} 天前）" if t["verified"] else "**缺 verified**"
        out.append(f"## {rel}")
        out.append("")
        out.append(f"{vnote} · 抽取 **{len(ents)}** 个实体 · 保留 {len(kept)} · 丢弃 {len(dropped)}")
        out.append("")
        if kept:
            out.append("| 实体 | 类型 | 命中 | 会话 | 密度 | top1（密度最高） | 锚点（最早≥3条） | 置信 | 豁免N |")
            out.append("|---|---|---|---|---|---|---|---|---|")
            for k in kept[:25]:
                t1 = f"{k['when']} {k['title']}" if k["title"] else "—"
                a1 = f"{k['a_when']} {k['a_title']}({k['a_hits']}条)" if k["a_title"] else "无有效锚点"
                out.append(f"| `{k['entity']}` | {k['kind']} | {k['total']} | {k['nsess']} | "
                           f"{k['density']*100:.1f}% | {t1} | {a1} | {k['conf']} | "
                           f"{'✅' if k['exempt'] else ''} |")
            if len(kept) > 25:
                out.append(f"| … | | | | | | | 还有 {len(kept)-25} 个 | |")
        else:
            out.append("_（没有实体通过过滤）_")
        if dropped:
            out.append("")
            out.append("丢弃：" + "、".join(f"`{e}`({why})" for e, _, why in dropped[:12])
                       + (f" 等 {len(dropped)} 个" if len(dropped) > 12 else ""))
        out.append("")

    out.insert(7, f"- 实体总数: **{tot_ent}**，被过滤丢弃 **{tot_dropped}**\n")
    out.append("---")
    out.append("")
    out.append("## 排序对比：密度归一化 vs 绝对命中数")
    out.append("")
    out.append(f"抄写型候选（读过该 note 全文的会话）累计排除 **{tot_copy}** 次。")
    out.append("")
    if diffs:
        out.append("| 篇 | 实体 | 绝对命中 top1 | 密度 top1 | 变化原因 |")
        out.append("|---|---|---|---|---|")
        for rel, e, b, d in diffs[:40]:
            why = f"命中 {b['hits']}条/{b['mcount']}消息({b['hits']/b['mcount']*100:.1f}%) → {d['hits']}条/{d['mcount']}消息({d['density']*100:.1f}%)"
            out.append(f"| {rel.split('/')[-1]} | `{e}` | {b['sid'][:20]} | {d['sid'][:20]} | {why} |")
        if len(diffs) > 40:
            out.append(f"| … | | | | 还有 {len(diffs)-40} 处 |")
    else:
        out.append("_（没有差异：两种排序的 top1 完全一致）_")
    con.close()

    text = "\n".join(out)
    if args.output:
        p = Path(args.output).expanduser()
        write_text(p, text + "\n")
        print(color(f"✔ 已写入 {p}（{len(text)} 字符，{len(targets)} 篇）", C_GRN, c))
    else:
        print(text)
    return 0


# ---------------------------------------------------------------- dream 核心

DREAM_DEFAULT_OUT = os.environ.get("AMK_DREAM_OUT") or "dream-output"
DREAM_TMP_NAME = ".tmp"
LOCK_NAME = ".dream-lock"


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _inside_vault(vault: Path, rel: str) -> Path:
    """把提案里的相对路径钉死在 vault 内。

    manifest 里的 `path` / `target` 最终会走到 `os.replace`，而提案内容来自模型判断
    （`dream-semantic --llm-page` 让模型整篇写），所以必须防 `../` 穿越 ——
    否则一份被污染的 manifest 就能写到 vault 之外。
    """
    root = vault.resolve()
    p = (root / rel).resolve()
    try:
        p.relative_to(root)
    except ValueError:
        raise RuntimeError(f"拒绝写入 vault 之外的路径：{rel}")
    return p


def dream_safe_write(path: Path, text: str, tmp_dir: Path) -> None:
    """原子写：tmp 落在 dream-output/.tmp/，同卷 os.replace，跨卷 shutil.move。

    物理保证：本函数（以及整个 dream 代码路径）拒绝任何指向 L1 记忆目录的目标。
    判定用「目录段相等」而不是子串：`.../agent-memory-kit/tests/...` 是工具自身目录，
    不该被拦（子串匹配实测误伤，导致 kit 内跑 fixture 直接 RuntimeError）。
    """
    if any(part == FLAT_DIR for part in Path(path).parts):
        raise RuntimeError(f"dream 不得写 {FLAT_DIR}/：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tmp = tmp_dir / f"{path.name}.{os.getpid()}.tmp"
    tmp.write_text(text, encoding="utf-8", newline="\n")   # 程序产物统一 LF，别跟着平台漂
    try:
        if path.parent.stat().st_dev != tmp.stat().st_dev:
            raise OSError("cross-device")
        os.replace(tmp, path)
    except OSError:
        shutil.move(str(tmp), str(path))
        if not path.exists():
            raise


def _pid_alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


class DreamLock:
    """`.dream-lock`：写入 {pid, start_time, vault}，正常/异常(可捕获)退出都删除。

    已知边界：`kill -9` 由内核直接终止进程，finally 与 atexit 都不会执行 —— 锁会残留。
    下次 dream 启动或 dream-status 会检测 pid 是否存活，残留时提示「可安全删除」并自动接管。
    """

    def __init__(self, vault: Path):
        self.path = vault / LOCK_NAME
        self.payload = {"pid": os.getpid(),
                        "start_time": datetime.now().isoformat(timespec="seconds"),
                        "vault": str(vault)}
        self._registered = False

    def acquire(self) -> bool:
        if self.path.exists():
            old = {}
            try:
                old = json.loads(self.path.read_text(encoding="utf-8"))
            except Exception:
                pass
            pid = old.get("pid")
            if pid and int(pid) != os.getpid() and _pid_alive(pid):
                print(f"❌ 已有 dream 在运行（pid {pid}，开始于 {old.get('start_time')}）")
                return False
            print(f"⚠ 发现残留锁（pid {pid} 已不存在），自动接管")
        self.path.write_text(json.dumps(self.payload, ensure_ascii=False), encoding="utf-8")
        atexit.register(self.release)
        for sig in (getattr(signal, "SIGINT", None), getattr(signal, "SIGTERM", None)):
            if sig is None:
                continue
            try:
                signal.signal(sig, self._on_signal)
            except (ValueError, OSError):
                pass
        self._registered = True
        return True

    def _on_signal(self, signum, frame):
        self.release()
        sys.exit(130)

    def release(self):
        try:
            if self.path.exists():
                self.path.unlink()
                print("🔓 已释放 .dream-lock")
        except OSError:
            pass


# Phase 1：按结构判 fact_type（本次只记录，不参与判定，等 C 方案再分流）
def classify_fact_type(body: str) -> str:
    rows = re.findall(r"^\s*\|.+\|\s*$", body, re.MULTILINE)
    ids = len(re.findall(r"\b[a-f0-9]{10,16}\b", body))
    paths = len(re.findall(r"[A-Za-z]:[\\/]|(?:^|[\s(`])/[\w.\-]+/[\w.\-]+", body))
    if len(rows) >= 4 and (ids >= 2 or paths >= 3):
        return "config_list"
    if re.search(r"^\s*\d+[.、]\s+\S", body, re.MULTILINE) or \
       re.search(r"^#{1,3}\s*(步骤|操作|流程|怎么做)", body, re.MULTILINE):
        return "procedure"
    if re.search(r"踩坑|失败|报错|不生效|坑点|Error|failed|不通", body):
        return "troubleshooting"
    if rows or re.search(r"^\s*[-*]\s+`", body, re.MULTILINE):
        return "reference"
    return "unknown"


# Phase 3：只抽「可机械比较」的声明（端口 / 版本），用于和证据做值比对
# 分隔符必须容忍 Markdown 语法：`| 端口 | 9900 |`（表格）、`**版本**：v4.5.3`（粗体）。
# 初版只写了 [\s:：=是为]，实测在真库漏抽 5/8 条声明 —— 这是假阴性，比误报更危险。
# port 必须带词边界：否则 `hindsight-export-2026-06-30` 里的 "export" 会被当成端口键，
# 把年份 2026 抽成端口值（实测）。
_SEP = r"[\s|*:：=是为\-—~`'\"]{0,8}"
_KEYS = {
    "端口": r"(?:端口|(?<![A-Za-z])port(?![A-Za-z]))",
    "版本": r"(?:版本|(?<![A-Za-z])version(?![A-Za-z]))",
}
# 同一句的切分符：中文标点 + 换行 + 字面反斜杠n / 反斜杠r（消息里的换行常是 JSON 转义的）
SEG_SPLIT = re.compile("[。；;！!？?" + chr(10) + "]|" + chr(92) * 2 + "[nr]")
CLAIM_PATTERNS = [
    ("端口", re.compile(_KEYS["端口"] + r"\s*(?:号)?" + _SEP + r"(\d{2,5})", re.IGNORECASE)),
    ("版本", re.compile(_KEYS["版本"] + _SEP + r"(v?\d+\.\d+\.\d+)", re.IGNORECASE)),
]
_IPPORT_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?=:)")


def strip_ipliteral(text: str) -> str:
    """`127.0.0.1:<PORT>` → `:<PORT>`。端口值不能取到 IP 的第一段（实测取到 127）。"""
    return _IPPORT_RE.sub("", text)


def is_year_like(val: str, text: str, end: int) -> bool:
    """2026 这类 4 位数字后面跟 - / . 或「年」→ 是年份不是端口。"""
    if len(val) != 4 or not val.isdigit():
        return False
    if not (1900 <= int(val) <= 2100):
        return False
    return text[end:end + 1] in ("-", "/", ".", "年", "月")


def claim_subject(line: str):
    """claim 的主语（服务名/文件名），用于排除「证据里是另一个服务的端口」这类张冠李戴。

    只看「端口/版本」**之前**的部分：同一行后面的路径/URL 不是主语
    （实测 `` `<SERVICE>` 的端口是 <PORT>。服务目录 `<SERVICE_DIR>/freellmapi/` ``
    抽成了 Hermes —— 路径抢了主语）。
    版本号也不能当主语：`0.0.0` 是 `0.0.0.0` 的前缀。
    """
    mk = re.search(r"(?:端口|版本|(?<![A-Za-z])port(?![A-Za-z])|(?<![A-Za-z])version(?![A-Za-z]))",
                   line, re.IGNORECASE)
    head = line[:mk.start()] if mk else line
    for e, kind in extract_entities(head):
        if kind in ("code", "cn-ctx", "url", "path", "hexid"):
            return e.split("/")[-1].strip("`") or None
    m = re.search(r"`([^`]{3,40})`", head)
    return m.group(1) if m else None


def table_subject(line: str, key: str):
    """表格行/带修饰的声明：主语取「端口」前的修饰词（API 端口 → API、代理端口 → 代理）。

    表格里同一个 key 会出现多次（代理端口 <PORT_A> / API 端口 <PORT_B>），
    用文件名兜底会让它们互相否定（实测误报），修饰词才是真正的主语。
    """
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    key_re = r"(?:端口|port|版本|version)"
    # 1) key 前面的修饰词
    for cell in cells:
        m = re.search(r"([A-Za-z0-9_\-\u4e00-\u9fa5]{1,20})\s*" + key_re, cell, re.IGNORECASE)
        if m:
            w = m.group(1).strip("*` -_")
            if w and w.lower() not in ("的", "个", "该", "此", "本", "号"):
                return w
    # 2) 同行其他单元格里的标识符（`| 端口 | <PORT> LISTENING（<PROCESS>） |`）
    for cell in cells:
        if re.search(key_re, cell, re.IGNORECASE):
            continue
        for e, kind in extract_entities(cell):
            if kind in ("code", "path", "cn-ctx", "hexid", "url"):
                return e.split("/")[-1].strip("`")
        m = re.search(r"\b([A-Z][a-z]+[A-Z][A-Za-z0-9]*|[A-Za-z][A-Za-z0-9]*[0-9][A-Za-z0-9]*)\b", cell)
        if m:
            return m.group(1)
    return None


def default_subject(note_stem: str):
    """文件级默认主语：表格行/粗体列表行本身没主语，用文件名兜底。

    `qmd-embed问题` → qmd-embed；`smart-connections配置` → smart-connections。
    兜底主语必须真的出现在证据的同一句里才算数，所以它只减少假阴性，不会放宽误报。
    """
    s = re.sub(r"(问题|配置|现状|规范|平台|环境|工具|路径|合集|记录|清单|说明)$", "", note_stem or "")
    s = s.strip("-_ ·")
    return s if len(s) >= 3 else None


def extract_claims(body: str, note_stem: str = None):
    """返回 [{key, value, line, raw, subject}]。只收数值型声明。

    subject 是硬要求：没有主语的 claim（如「检查端口 18001 是否开放」）不参与判定 ——
    实测这条规则漏掉的代价是 5 条全错的 contradicted（<PORT> vs GitHub 的 443、
    <PORT> vs 另一个 MCP 服务的 <OTHER_PORT>），正是「看似有据可查、实则张冠李戴」。
    """
    out = []
    dsubj = default_subject(note_stem) if note_stem else None
    for i, line in enumerate(body.split("\n"), 1):
        # 先剥 IP 主体：`127.0.0.1:<PORT>` 里的 127 不是端口（实测被抽成端口 127）。
        # 必须在匹配前剥，否则「端口」键前面只要出现 IP 就会张冠李戴。
        scan = strip_ipliteral(line)
        for key, pat in CLAIM_PATTERNS:
            ms = list(pat.finditer(scan))
            # 一行里出现多个同类值 → 主语和值无法一一对应（实测会把 <PORT> 和 443 混在一行里
            # 判成「443 应该是 2222」），直接跳过该行这类 claim
            if len(ms) != 1:
                continue
            m = ms[0]
            # 2026 这类年份不是端口（`hindsight-export-2026-06-30` 实测被抽成端口）
            if key == "端口" and is_year_like(m.group(1), scan, m.end()):
                continue
            subj = claim_subject(line)
            # 主语就是值本身（如「- 版本 v0.3.1」抽到 v0.3.1）→ 没有主语可用
            if subj and subj.strip() == m.group(1):
                subj = None
            # 表格行 / 粗体列表行没有主语 → 表格取「端口」前的修饰词（API/代理），
            # 列表行用文件级默认主语兜底
            if not subj:
                if line.lstrip().startswith("|"):
                    subj = table_subject(line, key)
                else:
                    subj = dsubj
            out.append({"key": key, "value": m.group(1), "line": i,
                        "raw": line.strip()[:160], "subject": subj})
    return out


def values_of_key(content: str, key: str):
    for k, pat in CLAIM_PATTERNS:
        if k == key:
            return pat.findall(content)
    return []


def subj_in(text: str, subj: str) -> bool:
    """主语按词边界匹配：mihomo 不能命中 mihomo_test（实测踩到，把测试实例的 7899 当成主配置）。"""
    return re.search(r"(?<![A-Za-z0-9_])" + re.escape(subj) + r"(?![A-Za-z0-9_])",
                     text, re.IGNORECASE) is not None


# tool 消息里的「笔记内容展示」不是运行时证据：会话里 read_file 出来的笔记副本会被当成事实，
# 于是「笔记 A 说 <NEW_PORT> / 笔记 B 展示旧版 <OLD_PORT>」变成拿笔记否定笔记（循环证据）。
# read_file 的输出带 `12|` 行号前缀，这是最可靠的识别特征。
_NOTE_COPY_LINE_RE = re.compile(r"(?m)^\s*\d+\|")
_NOTE_COPY_TOOLS = {"read_file", "cat", "get_content", "mcp_obsidian_vault_read"}


def is_note_copy(msg: dict) -> bool:
    """该 tool 消息是否是「文件内容展示」而非真实命令输出。"""
    if (msg.get("role") or "") != "tool":
        return False
    content = msg.get("content") or ""
    if len(_NOTE_COPY_LINE_RE.findall(content)) >= 3:      # 至少 3 行带行号
        return True
    return (msg.get("tool_name") or "").lower() in _NOTE_COPY_TOOLS


def entity_evidence_messages(cur, entity: str, sid: str, limit: int = 20, require_key=None):
    """取某会话里命中该实体的具体消息（tool/user），带 excerpt。

    排序：tool 优先（实测输出可信），再按时间新到旧。
    require_key：只保留可能含该键值的消息（SQL 预筛，避免把 40 条命中全拉进内存）。
    """
    expr = '"' + entity + '"'
    extra = ""
    if require_key == "端口":
        extra = " AND (m.content LIKE '%端口%' OR m.content LIKE '%port%')"
    elif require_key == "版本":
        extra = " AND (m.content LIKE '%版本%' OR m.content LIKE '%version%')"
    cur.execute(
        f"""SELECT m.id, m.role, m.timestamp, m.content, m.tool_name FROM messages_fts_trigram f
           JOIN messages m ON m.id = f.rowid
           WHERE f.messages_fts_trigram MATCH ?
             AND m.session_id = ? AND m.role NOT IN ('assistant', 'session_meta'){extra}
           ORDER BY (m.role = 'tool') DESC, m.timestamp DESC LIMIT ?""",
        (expr, sid, limit),
    )
    out = []
    for mid, role, ts, content, tool_name in cur.fetchall():
        content = content or ""
        idx = content.find(entity)
        if idx < 0:
            idx = 0
        s = max(0, idx - 120)
        excerpt = content[s: idx + len(entity) + 160].replace("\n", " ").strip()
        out.append({"message_id": mid, "role": role, "ts": ts, "tool_name": tool_name,
                    "excerpt": excerpt, "content": content})
    return out


def parse_lookback(s) -> float:
    """'30d' → 30；'7' → 7；'12h' → 0.5；'0'/'' → 0（不限）。"""
    s = (s or "").strip().lower()
    if not s or s in ("0", "all"):
        return 0.0
    m = re.match(r"(\d+(?:\.\d+)?)\s*([dhm]?)", s)
    if not m:
        return 0.0
    n = float(m.group(1))
    return n * {"d": 1.0, "h": 1 / 24, "m": 1 / 1440}[m.group(2) or "d"]


def cmd_dream(args):
    vault = Path(args.vault).expanduser().resolve()
    out_root = Path(args.out).expanduser().resolve()
    tmp_dir = out_root / DREAM_TMP_NAME
    db_path = Path(args.state_db).expanduser() if args.state_db else default_config_path().parent / "state.db"
    if not db_path.exists():
        print(f"state.db 不存在：{db_path}")
        return 2
    l0_path = Path(args.l0_path).expanduser() if args.l0_path else default_config_path().parent / "memories" / "MEMORY.md"
    mem_root = vault / "agent-memory"

    lock = DreamLock(vault)
    if not lock.acquire():
        return 1
    con = None
    try:
        # ── Phase 1 Orient
        index_path = mem_root / "index.md"
        known = []
        if index_path.exists():
            known = re.findall(r"\[\[([^\]]+)\]\]", read_text(index_path))
        l0_chars = 0
        if l0_path.exists():
            l0_chars = len(read_text(l0_path))
        print(f"Phase 1 Orient: 索引条目 {len(known)} 个 · L0 {l0_chars} 字符 ({l0_path.name})")

        # ── Phase 2 Gather
        con = open_state_db(db_path)
        cur = con.cursor()
        before_ts = datetime.now().timestamp() - args.exclude_recent_hours * 3600 if args.exclude_recent_hours > 0 else None
        lb_days = parse_lookback(args.lookback)
        after_ts = datetime.now().timestamp() - lb_days * 86400 if lb_days > 0 else None
        if after_ts:
            print(f"  lookback: 只看最近 {lb_days:g} 天内的会话")
        excl_src = tuple(s.strip() for s in args.exclude_sources.split(",") if s.strip())
        cnt_cache, copy_cache = {}, {}

        targets = []
        for sub in ("facts", "procedures"):
            d = mem_root / sub
            if not d.exists():
                continue
            for p in sorted(d.glob("*.md")):
                if args.only and args.only not in p.name:
                    continue
                fm, body = split_frontmatter(read_text(p))
                verified, age = None, None
                if fm:
                    m = re.search(r"^verified\s*:\s*(\d{4}-\d{2}-\d{2})", fm, re.MULTILINE)
                    if m:
                        verified = m.group(1)
                        try:
                            age = (date.today() - datetime.strptime(verified, "%Y-%m-%d").date()).days
                        except ValueError:
                            age = None
                if args.only_expired and age is not None and age <= args.max_age_days:
                    continue
                targets.append({"path": p, "verified": verified, "age": age, "body": body})

        items, counters = [], {"contradicted": 0, "stale": 0, "unverifiable": 0}
        for t in targets:
            rel = t["path"].relative_to(vault).as_posix()
            note_ts = None
            if t["verified"]:
                try:
                    note_ts = datetime.strptime(t["verified"], "%Y-%m-%d").timestamp()
                except ValueError:
                    pass
            copy_hit = False      # 本 note 是否有实体「只剩抄写候选」（unverifiable 时据此标 low(抄写)）
            note_copy_hit = False  # 是否排除了「笔记副本」证据（循环证据防护）
            ents = extract_entities(t["body"])
            claims = extract_claims(t["body"], t["path"].stem)
            ftype = classify_fact_type(t["body"])

            # 实体数 <3 → unverifiable + low（D3/验收规则）
            if len(ents) < 3:
                items.append({"target": rel, "sha": sha256_file(t["path"]), "fact_type": ftype,
                              "verified": t["verified"], "age": t["age"],
                              "verdict": "unverifiable", "confidence": "low",
                              "claim": None, "evidence": None,
                              "note": f"实体数 {len(ents)} < 3"})
                counters["unverifiable"] += 1
                continue

            best = None          # 候选 contradicted/stale
            checked = 0
            # 没有「端口/版本」声明 → 本版无法机械判定，直接 unverifiable（不浪费查询）
            if not claims:
                items.append({"target": rel, "sha": sha256_file(t["path"]), "fact_type": ftype,
                              "verified": t["verified"], "age": t["age"],
                              "verdict": "unverifiable", "confidence": "low",
                              "claim": None, "evidence": None,
                              "note": "无端口/版本声明，本版不判定"})
                counters["unverifiable"] += 1
                continue

            for e, kind in ents:
                try:
                    total, nsess, rows, _ = fts_entity_hits(
                        cur, e, top=10, before_ts=before_ts,
                        exclude_sources=excl_src, after_ts=after_ts)
                except Exception:
                    continue
                checked += 1
                if not rows:
                    continue
                cands = []
                for sid, hits, t0 in rows:
                    if is_copying_session(cur, sid, t["path"].name, note_ts, copy_cache):
                        continue
                    cands.append({"sid": sid, "hits": hits, "t0": t0,
                                  "density": hits / session_msg_count(cur, sid, cnt_cache)})
                copy_only = False
                if not cands:
                    cands = [{"sid": s, "hits": h, "t0": t0,
                              "density": h / session_msg_count(cur, s, cnt_cache)}
                             for s, h, t0 in rows]
                    copy_only = True
                    copy_hit = True
                cands.sort(key=lambda x: -x["density"])
                top = cands[:5]

                for claim in claims:
                    if not claim["subject"]:
                        continue
                    for c in top:
                        msgs = entity_evidence_messages(cur, e, c["sid"], limit=20,
                                                        require_key=claim["key"])
                        for msg in msgs:
                            # 循环证据防护：tool 消息里 read_file 出来的笔记副本不是运行时事实，
                            # 拿它判定等于「笔记 A 否定笔记 B」。直接排除，宁可少判不可假判。
                            if is_note_copy(msg):
                                note_copy_hit = True
                                continue
                            # 键值对必须「主语 + 端口关键词 + 值」紧邻出现：
                            # subject 要落在 port/端口 前面 80 字符内。仅靠「同一段窗口」
                            # 会把 URL 里的仓库名和 GitHub 的 443 绑在一起（实测踩到）。
                            subj = claim["subject"]
                            vpat = dict(CLAIM_PATTERNS)[claim["key"]]
                            scan = strip_ipliteral(msg["content"])
                            hit = None
                            for vm in vpat.finditer(scan):
                                if vm.group(1) == claim["value"]:
                                    continue
                                if claim["key"] == "端口" and is_year_like(vm.group(1), scan, vm.end()):
                                    continue
                                prefix = scan[max(0, vm.start() - 80): vm.start()]
                                # 只看同一句内的主语：跨句会绑错（实测「mihomo 透明代理…。1. 探测…端口 22」）
                                # 消息里的换行常是字面 \n（JSON 转义），必须一起切
                                seg = SEG_SPLIT.split(prefix)[-1]
                                # URL / 路径里的名字不算主语：证据里常见
                                # "Cloning into 'freellmapi'... https://github.com/.../freellmapi.git port 443"，
                                # 仓库名不是服务端口的主人（实测第 6 个误报模式）
                                seg = re.sub(r"https?://\S+|[A-Za-z]:[\\/]\S+", " ", seg)
                                if not subj_in(seg, subj):
                                    continue
                                hit = vm
                                break
                            if hit is None:
                                continue
                            found = [hit.group(1)]
                            newer = (msg["ts"] or 0) > (note_ts or 0)
                            if msg["role"] == "tool" or newer:
                                verdict = "contradicted" if msg["role"] == "tool" else "stale"
                                # 置信度三档：tool 运行时输出 = high；user 陈述且晚于笔记 = medium
                                # （用户说「升到 v2.5.3 了」比笔记新，但不是运行时实测）；抄写候选一律降级
                                if copy_only:
                                    conf = "low(抄写)"
                                elif msg["role"] == "tool":
                                    conf = "high"
                                else:
                                    conf = "medium"
                                if best is None or (verdict == "contradicted" and best["verdict"] != "contradicted"):
                                    s0 = max(0, hit.start() - 150)
                                    best = {"verdict": verdict, "confidence": conf,
                                            "claim": claim, "entity": e,
                                            "session_id": c["sid"], "message_id": msg["message_id"],
                                            "role": msg["role"], "ts": msg["ts"],
                                            "excerpt": scan[s0: hit.end() + 150].replace("\n", " ").strip(),
                                            "found_value": found[0],
                                            "proposed_edit": {
                                                "old": claim["raw"],
                                                "new": claim["raw"].replace(claim["value"], found[0], 1)}}
                    if best and best["verdict"] == "contradicted" and best["confidence"] == "high":
                        break
                if best and best["verdict"] == "contradicted" and best["confidence"] == "high":
                    break

            if best:
                item = {"target": rel, "sha": sha256_file(t["path"]), "fact_type": ftype,
                        "verified": t["verified"], "age": t["age"],
                        "verdict": best["verdict"], "confidence": best["confidence"],
                        "claim": best["claim"],
                        "proposed_edit": best["proposed_edit"],
                        "evidence": {"entity": best["entity"],
                                     "session_id": best["session_id"],
                                     "message_id": best["message_id"],
                                     "role": best["role"],
                                     "timestamp": best["ts"],
                                     "excerpt": best["excerpt"],
                                     "found_value": best["found_value"]}}
                counters[best["verdict"]] += 1
            else:
                item = {"target": rel, "sha": sha256_file(t["path"]), "fact_type": ftype,
                        "verified": t["verified"], "age": t["age"],
                        "verdict": "unverifiable",
                        "confidence": "low(抄写)" if copy_hit else "low",
                        "claim": None, "evidence": None,
                        "note": f"扫了 {checked} 个实体，无对立值证据"
                                + ("（候选会话全是读过本文的抄写型）" if copy_hit else "")
                                + ("（部分证据是笔记副本，已排除）" if note_copy_hit and not copy_hit else "")}
                counters["unverifiable"] += 1
            items.append(item)

        # ── Phase 4 Propose
        for i, it in enumerate(items, 1):
            it["id"] = f"p{i:03d}"
            it["status"] = "pending"
            it["applied_at"] = None

        run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + os.urandom(2).hex()
        run_dir = out_root / f"{date.today().isoformat()}-{run_id}"
        manifest = {"version": 1, "run_id": run_id,
                    "generated_at": datetime.now().isoformat(timespec="seconds"),
                    "vault": str(vault), "state_db": str(db_path),
                    "l0_path": str(l0_path),
                    "params": {"max_age_days": args.max_age_days,
                               "only_expired": bool(args.only_expired),
                               "exclude_recent_hours": args.exclude_recent_hours,
                               "exclude_sources": list(excl_src)},
                    "stats": {"notes": len(items), **counters}, "items": items}

        lines = [f"# dream 提案 — {date.today().isoformat()}", "",
                 f"- run: `{run_id}`",
                 f"- vault: `{vault}`",
                 f"- state.db: `{db_path}`",
                 f"- 扫描: **{len(items)} 篇** | contradicted **{counters['contradicted']}** · "
                 f"stale **{counters['stale']}** · unverifiable **{counters['unverifiable']}**",
                 "",
                 "> 本目录只含提案。写入 L1 必须执行 `amk.py dream-apply <run-dir> --yes`，",
                 "> 且 apply 会校验目标文件的 sha256 与生成提案时一致。", ""]
        flagged = [it for it in items if it["verdict"] != "unverifiable"]
        if flagged:
            lines.append("## 需要人工判断的条目")
            lines.append("")
            for it in flagged:
                ev = it["evidence"]
                when = datetime.fromtimestamp(ev["timestamp"]).strftime("%Y-%m-%d %H:%M") if ev["timestamp"] else "?"
                lines += [f"### {it['id']} `{it['target']}` — **{it['verdict']}** / {it['confidence']}",
                          "",
                          f"- fact_type: `{it['fact_type']}` · verified: `{it['verified']}`（{it['age']} 天前）",
                          f"- 声称（第 {it['claim']['line']} 行）：`{it['claim']['raw']}`",
                          f"- 证据：{when} `{ev['session_id']}` message #{ev['message_id']} (role={ev['role']})",
                          f"  > {ev['excerpt'][:300]}",
                          f"- 证据里的值：**{ev['found_value']}**（声称的是 {it['claim']['value']}）",
                          f"- 建议改法：`{it['proposed_edit']['old']}` → `{it['proposed_edit']['new']}`",
                          ""]
        rest = [it for it in items if it["verdict"] == "unverifiable"]
        if rest:
            lines += ["## unverifiable（不产出提案）", "", "| id | 目标 | fact_type | 原因 |", "|---|---|---|---|"]
            for it in rest:
                lines.append(f"| {it['id']} | `{it['target']}` | {it['fact_type']} | {it.get('note','')} |")
            lines.append("")

        text_md = "\n".join(lines)
        if args.dry_run:
            print(text_md)
            print(f"\n[dry-run] 未写文件。将写入：{run_dir}")
        else:
            dream_safe_write(run_dir / "manifest.json",
                             json.dumps(manifest, ensure_ascii=False, indent=2), tmp_dir)
            dream_safe_write(run_dir / "proposal.md", text_md, tmp_dir)
            print(f"✔ 提案已写入 {run_dir}")
            print(f"  contradicted {counters['contradicted']} · stale {counters['stale']} · "
                  f"unverifiable {counters['unverifiable']}")
        return 0
    finally:
        if con is not None:
            con.close()
        lock.release()


def cmd_dream_apply(args):
    run_dir = Path(args.run_dir).expanduser().resolve()
    mpath = run_dir / "manifest.json"
    if not mpath.exists():
        print(f"manifest 不存在：{mpath}")
        return 2
    manifest = json.loads(read_text(mpath))
    vault = Path(manifest["vault"]).resolve()
    tmp_dir = Path(manifest.get("out_tmp") or (run_dir / DREAM_TMP_NAME))
    items = manifest["items"]
    if args.only:
        want = {s.strip() for s in args.only.split(",") if s.strip()}
        items = [it for it in items if it["id"] in want]
    if getattr(args, "types", None):
        want_types = {s.strip().lower() for s in args.types.split(",") if s.strip()}
        items = [it for it in items
                 if str(it.get("action") or it.get("verdict") or "").lower() in want_types]
    if getattr(args, "min_confidence", None):
        order = {"low": 0, "medium": 1, "high": 2}
        floor = order.get(str(args.min_confidence).lower(), 0)
        items = [it for it in items
                 if order.get(str(it.get("confidence", "")).lower(), 0) >= floor]

    todo = [it for it in items if it["status"] == "pending"
            and (it.get("proposed_edit") or it.get("create_file"))]
    if not todo:
        print(f"没有 pending 且带 proposed_edit/create_file 的条目（{len(items)} 条已筛）")
        return 0

    # 第一轮：全部校验，任何一条不匹配就整体拒绝。
    # edit  → 目标必须存在且 sha256 与提案时一致
    # create → 路径必须在 vault 内、必须是 .md；已存在则要求 overwrite + sha 一致
    bad = []
    for it in todo:
        cf = it.get("create_file")
        if cf:
            rel = str(cf.get("path") or "")
            if not rel.endswith(".md"):
                bad.append((it, f"create 路径不是 .md：{rel!r}"))
                continue
            p = (vault / rel).resolve()
            try:
                p.relative_to(vault)
            except ValueError:
                bad.append((it, f"路径越出 vault：{rel}"))
                continue
            if p.exists():
                if not cf.get("overwrite"):
                    bad.append((it, "目标已存在（提案未标记 overwrite）"))
                elif not cf.get("sha"):
                    bad.append((it, "覆盖已存在文件必须带 sha256（与 edit 一致）"))
                elif sha256_file(p) != cf["sha"]:
                    bad.append((it, "目标在提案后被修改（sha256 不匹配）"))
            continue
        try:
            target = _inside_vault(vault, it["target"])
        except RuntimeError as e:
            bad.append((it, str(e)))
            continue
        if not target.exists():
            bad.append((it, "目标文件不存在"))
            continue
        cur_sha = sha256_file(target)
        if cur_sha != it["sha"]:
            bad.append((it, f"sha256 不匹配：磁盘 {cur_sha[:12]}… vs 提案 {it['sha'][:12]}…"))
    if bad:
        print("❌ 拒绝写入（先修复下列条目）：")
        for it, why in bad:
            print(f"   {it['id']} {it.get('target') or it.get('create_file', {}).get('path')} — {why}")
        return 1

    print(f"{'[dry-run] ' if not args.yes else ''}待应用 {len(todo)} 条：\n")
    for it in todo:
        cf = it.get("create_file")
        if cf:
            print(f"--- {it['id']} {'覆盖' if cf.get('overwrite') else '新建'} {cf['path']}"
                  f"（{len(cf['content'])} 字 / {it.get('confidence')}）")
            print(f"    理由：{it.get('reason', '')}")
        else:
            print(f"--- {it['id']} {it['target']} "
                  f"({it.get('verdict') or it.get('action')}/{it.get('confidence')})")
            print(f"  - {it['proposed_edit']['old']}")
            print(f"  + {it['proposed_edit']['new']}")
    if not args.yes:
        print("\n[dry-run] 未写入任何文件。加 --yes 才会真正写入。")
        return 0

    # ── 备份：写盘前把将被改动的原文件字节存进 <run>/backup/，供 dream-restore 撤销。
    #    文件名把 `/` 编成 `__`：路径里不能出现名为 agent-memory 的目录段（dream_safe_write 拒写）。
    backup_dir = run_dir / "backup"
    back_idx = {"vault": str(vault), "created_at": datetime.now().isoformat(timespec="seconds"),
                "files": {}}
    for it in todo:
        cf = it.get("create_file")
        rel = cf["path"] if cf else it["target"]
        if rel in back_idx["files"]:
            continue
        p = _inside_vault(vault, rel)
        entry = {"path": rel, "existed": p.exists()}
        if p.exists():
            raw = p.read_bytes()
            bp = backup_dir / "files" / (rel.replace("/", "__") + ".orig")
            bp.parent.mkdir(parents=True, exist_ok=True)
            bp.write_bytes(raw)
            entry["backup_file"] = bp.relative_to(run_dir).as_posix()
            entry["sha256"] = sha256_file(p)
        back_idx["files"][rel] = entry
    dream_safe_write(backup_dir / "backup_index.json",
                     json.dumps(back_idx, ensure_ascii=False, indent=2), tmp_dir)

    changed = []
    for it in todo:
        cf = it.get("create_file")
        # 这一段是全项目唯一允许写 agent-memory/ 的代码路径（人工 --yes 触发），仍走原子替换
        if cf:
            p = _inside_vault(vault, cf["path"])          # 防 ../ 穿越
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(p.suffix + f".{os.getpid()}.tmp")
            # 新建文件统一 LF：仓库普遍 eol=lf，写成 CRLF 会让 diff 显示全文改动
            tmp.write_bytes(cf["content"].replace("\r\n", "\n").encode("utf-8"))
            os.replace(tmp, p)
            it["status"] = "applied"
            it["applied_at"] = datetime.now().isoformat(timespec="seconds")
            changed.append(cf["path"])
            print(f"✔ {it['id']} 已写入 {cf['path']}（{len(cf['content'])} 字）")
            continue
        target = _inside_vault(vault, it["target"])      # 同样防穿越
        text = read_text(target)
        old, new = it["proposed_edit"]["old"], it["proposed_edit"]["new"]
        if old not in text:
            print(f"⚠ {it['id']} 目标行已不存在，跳过：{it['target']}")
            it["status"] = "stale-evidence"
            continue
        _write_keep_eol(target, text.replace(old, new, 1))   # 保留原行尾，避免全文 diff
        it["status"] = "applied"
        it["applied_at"] = datetime.now().isoformat(timespec="seconds")
        changed.append(it["target"])
        print(f"✔ {it['id']} 已写入 {it['target']}")

    dream_safe_write(mpath, json.dumps(manifest, ensure_ascii=False, indent=2), tmp_dir)

    # 写入即盖章：被 dream 改过的笔记自带「哪天 / 谁 / 什么模型」，不靠文件末尾那行
    if getattr(args, "stamp", True) and changed:
        n_stamped = 0
        for rel in changed:
            st, _ = stamp_file(vault / rel, "dream-semantic", manifest.get("model"))
            n_stamped += (st == "stamped")
        print(f"已给 {n_stamped} 个文件写 updated / updated_by / model"
              f"（其余无 frontmatter 或本就一致）")

    # 记录最终 sha（盖章之后）—— restore 用它判断「apply 之后有没有被别人再改过」
    for rel in changed:
        e = back_idx["files"].get(rel)
        if e is not None and (vault / rel).exists():
            e["after_sha256"] = sha256_file(vault / rel)
    dream_safe_write(backup_dir / "backup_index.json",
                     json.dumps(back_idx, ensure_ascii=False, indent=2), tmp_dir)

    print(f"\n改了 {len(changed)} 个文件：" + ("、".join(changed) if changed else "无"))
    print("未做任何 git 操作。")

    # 索引同步（qmd-sync）尚未实现。明说一句，别让人以为已经同步过了。
    print("提示：qmd 索引未同步（qmd-sync 尚未实现），需手动跑索引同步")

    stale_n = sum(1 for it in todo if it.get("status") == "stale-evidence")
    if stale_n:
        # 部分应用比全失败更危险：退出码必须非 0，否则脚本/agent 会当成「全应用了」
        print(f"⚠ {stale_n} 条因目标行已不存在被跳过（其余已应用）—— 建议重新跑 dream 生成新提案")
        return 3
    return 0


def cmd_dream_restore(args):
    """撤销一次 dream-apply：按 <run>/backup/backup_index.json 还原被覆盖的文件、删除新建的文件。

    默认 dry-run；--yes 才写。若文件在 apply 之后又被改过（sha256 不一致）→ 整体拒绝，
    传 --force 才覆盖（会盖掉后续改动，慎用）。
    """
    run_dir = Path(args.run_dir).expanduser().resolve()
    idx_path = run_dir / "backup" / "backup_index.json"
    if not idx_path.exists():
        print(f"没有备份索引（未 apply 过，或旧版 apply 没留备份）：{idx_path}")
        return 2
    idx = json.loads(read_text(idx_path))
    vault = Path(idx.get("vault") or "").resolve()
    files = idx.get("files") or {}
    if not files:
        print("备份索引里没有文件记录")
        return 0
    plan, conflicts = [], []
    for rel, e in files.items():
        p = _inside_vault(vault, rel)
        if e.get("existed"):
            bp = run_dir / e.get("backup_file", "")
            if not bp.exists():
                conflicts.append((rel, "备份文件丢失"))
                continue
            exp = e.get("after_sha256") or e.get("sha256")
            if p.exists() and exp and sha256_file(p) != exp and not args.force:
                conflicts.append((rel, "apply 之后又被改过（sha256 不一致）→ 加 --force 才覆盖"))
                continue
            plan.append(("restore", rel))
        elif p.exists():
            plan.append(("delete", rel))
    if conflicts:
        print("❌ 拒绝还原（有冲突）：")
        for rel, why in conflicts:
            print(f"   {rel} — {why}")
        return 1
    if not plan:
        print("没有需要还原的文件（目标已与备份一致或不存在）")
        return 0
    verb = "将" if not args.yes else ""
    for op, rel in plan:
        print(f"{'[dry-run] ' if not args.yes else ''}{verb} {op}：{rel}")
    if not args.yes:
        print("\n[dry-run] 未改任何文件。加 --yes 才会真正还原。")
        return 0
    for op, rel in plan:
        p = _inside_vault(vault, rel)
        if op == "restore":
            e = files[rel]
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes((run_dir / e["backup_file"]).read_bytes())
        else:
            p.unlink()
    idx["restored_at"] = datetime.now().isoformat(timespec="seconds")
    dream_safe_write(idx_path, json.dumps(idx, ensure_ascii=False, indent=2),
                     run_dir / DREAM_TMP_NAME)
    print(f"✔ 已还原 {len(plan)} 个文件（备份索引已标 restored_at）")
    return 0


def _print_runtime_summary(out_root: Path):
    """最新 runtime 报告摘要。只显示，不参与 pending/applied 计数 —— 实测不能 apply。"""
    rt = sorted(out_root.glob("runtime-*.md"), key=lambda p: p.name, reverse=True)
    if not rt:
        return
    head = read_text(rt[0])[:1500]
    m = re.search(r"^- 结果: (.+)$", head, re.MULTILINE)
    when = re.search(r"^# runtime 实测报告 — (.+)$", head, re.MULTILINE)
    print(f"\n🩺 最新 runtime 报告：{rt[0].name}" + (f"（{when.group(1)}）" if when else ""))
    if m:
        print(f"   {m.group(1)}")
    print("   实测不进 apply，只作参考")


def cmd_dream_status(args):
    out_root = Path(args.out).expanduser().resolve()
    if not out_root.exists():
        print(f"目录不存在：{out_root}")
        return 0
    runs = sorted([p for p in out_root.iterdir() if p.is_dir() and (p / "manifest.json").exists()],
                  reverse=True)
    if not runs:
        print("还没有任何 dream 提案")
        _print_runtime_summary(out_root)
        return 0
    print(f"{'run':<40}{'生成时间':<21}{'条数':>5}{'pending':>9}{'applied':>9}{'其他':>7}")
    conf_total = 0
    for r in runs:
        try:
            m = json.loads(read_text(r / "manifest.json"))
        except Exception:
            continue
        items = m.get("items", [])
        pend = sum(1 for i in items if i.get("status") == "pending")
        appl = sum(1 for i in items if i.get("status") == "applied")
        conf_total += sum(1 for i in items
                          if i.get("task") == "conflict" and i.get("status") == "frozen")
        print(f"{r.name:<40}{m.get('generated_at',''):<21}{len(items):>5}{pend:>9}{appl:>9}"
              f"{len(items)-pend-appl:>7}")
    if conf_total:
        print(f"\n⚖ 待裁决冲突 {conf_total} 条（frozen；dream-apply 不会动它们，"
              f"人工裁决后直接改笔记）")
    # 锁状态
    vault = Path(args.vault).expanduser().resolve()
    lock = vault / LOCK_NAME
    if lock.exists():
        try:
            info = json.loads(read_text(lock))
        except Exception:
            info = {}
        alive = _pid_alive(info.get("pid"))
        print(f"\n🔒 .dream-lock 存在：pid {info.get('pid')} "
              f"({'运行中' if alive else '**进程已死 → 可安全删除**'})，开始于 {info.get('start_time')}")
    else:
        print("\n🔓 无 .dream-lock（没有 dream 在运行）")
    _print_runtime_summary(out_root)
    return 0


# ---------------------------------------------------------------- dream-semantic（语义层）
#
# 与 dream / verify 的三分工：
#   dream           = 读历史会话（state.db，离线）找「对立值」——数值型
#   verify          = 跑本机探针判断「此刻是否成立」——路径/命令/端口/配置
#   dream-semantic  = 读笔记互链与正文 → LLM 判断「缺口该补哪、wiki 该长什么样」——语义型
#
# 对应 Anthropic「components of agent memory」里 dreaming 的后两种用法：
#   (5) 补缺口：把指向缺失页的链接改指已有页，或补建页面
#   (2) 建记忆表示：为目录生成 wiki 索引（每篇一句摘要 + 分组）
#
# 四条不可破：
#   1. LLM 只当判断题助手：候选清单由代码给，答案必须落回清单（防幻觉路径）。
#   2. 语义产物一律只写 dream-output/；写入 L1 仍只有 dream-apply --yes 一条路。
#   3. 每次调用有超时、重试、总调用预算；单篇结果有长度上限。
#   4. 宁可不改也不许错配：置信度低于阈值、候选为空、内容校验不过 → keep。

SEM_SKIP_DIRS = {"对话记录", "reports", "archive", "templates", "scripts",
                 "dream-output", "node_modules"}
SEM_LINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(\|[^\]]*)?\]\]")
SEM_IMG_SUFFIX = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".pdf"}
SEM_MIN_CONF = 0.75
SEM_TITLE_MAX = 80
SEM_CREATE_MAX = 6000
SEM_CREATE_MIN = 300

SEM_SYS_GAP = (
    "你是 Obsidian 知识库的整理助手。给你一个断链 [[X]]、它的引用上下文，"
    "以及库内真实存在的候选笔记。判断该链接应该：link 到某个候选 / create 新页 / keep 原样。\n"
    "规则：\n"
    "1. 只有候选与链接名指同一个事物时才 link；近义但不同主题（如 Docker vs 沙箱）不许 link。\n"
    "   若候选正是「引用这个链接的那篇笔记」本身（自链接），不要 link，选 keep。\n"
    "   名称只局部重合（例如都含 Codex）不等于同一实体：类型/目录不同就 keep。\n"
    "2. 候选为空或都不合适时：若它是通用概念（可作为独立知识页）选 create，否则 keep。\n"
    "3. 只输出 JSON，不要解释。格式："
    '{"action":"link|create|keep","target":"<候选序号/路径/stem，keep 时留空>",'
    '"confidence":0.0,"reason":"不超过30字"}'
)

SEM_SYS_PAGE = (
    "你在为 Obsidian 知识库补一个缺失的概念页。这个库是个人 agent 的长期记忆，"
    "读者是未来的 agent 与本人。只根据给定的库内摘录写，不确定的内容不要编造；"
    "不要写「待补充」「TODO」这类空壳。\n"
    "输出 JSON：{\"content\":\"<整篇 markdown>\"}。硬性要求：\n"
    "- 以 YAML frontmatter 开头，必须含非空 tags（块数组，**全英文小写、无空格**）与 date\n"
    "- frontmatter 之后必须有一级标题 `# 标题`\n"
    "- 正文 300-800 字，有 2-4 个小节\n"
    "- 所有 [[链接]] **只能**用给定清单里出现过的名字；清单外的名字一个都不许写\n"
    "- 不要链接到自己"
)

SEM_SYS_WIKI = (
    "你在为一个 Obsidian 目录生成索引页（wiki 表示）。只做归纳，不发明内容。\n"
    "输出 JSON：{\"intro\":\"目录定位，60字内\","
    "\"groups\":[{\"name\":\"分组名\",\"items\":[{\"path\":\"目录内相对路径\",\"desc\":\"一句话，60字内\"}]}]}。\n"
    "每个给定文件必须出现在且只出现在一个分组里；分组数 2-6。"
)


def sem_norm(s: str) -> str:
    """链接名/文件名的归一化：全半角、大小写、空白、标点差异都不算差异。"""
    import unicodedata
    s = unicodedata.normalize("NFKC", s).lower()
    return re.sub(r"[\s\-_（）()【】\[\]·,.，。:：\"'’“”/\\]+", "", s)


def sem_index(vault: Path, skip_dirs):
    """库内全部笔记（用于判存在与抽候选）。skip 按目录段判断，不看子串。"""
    notes = []
    for p in sorted(vault.rglob("*.md")):
        rel = p.relative_to(vault)
        if any(part in skip_dirs or part.startswith(".") for part in rel.parts):
            continue
        notes.append({"rel": rel.as_posix(), "stem": p.stem,
                      "norm": sem_norm(p.stem), "path": p})
    return notes


def sem_is_auto_stub(text: str) -> bool:
    """是否 dream-semantic 自己生成的落点页（tags 含 auto-stub）。

    这类页的正文是「库内原文摘录」，若把它的引用计入断链统计，同一句原文会被数两次，
    严重时能靠 stub 互引把某个目标推过 min_hits —— 就是「左脚踩右脚」。所以：
      · 引用计数只算正常笔记（sem_broken_links）
      · 也不拿 stub 当摘录素材（sem_collect_mentions），避免摘录的摘录
    """
    fm, _ = split_frontmatter(text)
    if not fm:
        return False
    return "auto-stub" in [t.lower() for t in parse_tags(fm)[0]]


def sem_broken_links(notes, min_hits: int = 1):
    """扫全部笔记的 [[链接]]，返回 {目标: {count, refs[(file,line,raw,alias,ctx)]}}。

    判定「存在」用三种口径：路径式（去掉 .md）、同名文件、vault 内真实文件。
    代码块（``` 围栏）内的链接不算 —— 那里多半是语法示例（实测 8 处「模板残留」全是这类）。
    """
    rel_set = {n["rel"][:-3] for n in notes}
    stem_set = {n["stem"] for n in notes}
    broken = {}
    for n in notes:
        text = read_text(n["path"])
        is_stub = sem_is_auto_stub(text)
        lines = text.splitlines()
        in_fence = False
        for i, line in enumerate(lines, 1):
            if line.strip().startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            for m in SEM_LINK_RE.finditer(line):
                tgt = m.group(1).strip()
                if not tgt or Path(tgt).suffix.lower() in SEM_IMG_SUFFIX:
                    continue
                if tgt in rel_set or tgt.split("/")[-1] in stem_set:
                    continue
                d = broken.setdefault(tgt, {"count": 0, "normal": 0, "refs": []})
                d["count"] += 1
                if not is_stub:
                    d["normal"] += 1
                if len(d["refs"]) < 8:
                    d["refs"].append({"file": n["rel"], "line": i,
                                      "raw": m.group(0),
                                      "alias": (m.group(2) or "").lstrip("|"),
                                      "ctx": line.strip()[:160]})
    if min_hits > 1:
        # 只按正常笔记的引用数过门槛：落点页自己的摘录不能把目标抬进建页队列
        broken = {k: v for k, v in broken.items() if v.get("normal", 0) >= min_hits}
    return broken


def sem_candidates(target: str, notes, k: int = 8):
    """给断链目标找候选：归一化相似度 + 包含关系。只从真实笔记里取，绝不凭空生成。

    阈值 0.7 且**去掉数字后再比一次**：`2026-06-20 Codex 对话汇总` 与 `2026-06-30`
    靠日期数字就能凑到 0.7 的序列相似度，实测会把汇总页改链到某天的日志。
    只靠数字撞上的相似度一律不算。
    """
    import difflib
    tn = sem_norm(target)
    tt = re.sub(r"\d", "", tn)
    scored = []
    for n in notes:
        s = difflib.SequenceMatcher(None, tn, n["norm"]).ratio()
        if tn and n["norm"] and (tn in n["norm"] or n["norm"] in tn):
            s = max(s, 0.85)
        if s < 0.7:
            continue
        nn = re.sub(r"\d", "", n["norm"])
        base = difflib.SequenceMatcher(None, tt, nn).ratio() if (tt or nn) else 0.0
        if base < 0.6 and not (tt and nn and (tt in nn or nn in tt)):
            continue                             # 语义主体不像，只是数字像
        scored.append((s, n["rel"][:-3]))        # 去 .md：候选与 [[链接]] 同名可比
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [rel for _, rel in scored[:k]]


def sem_llm_config(args):
    """网关地址与 key：参数 > 环境变量 > Hermes config.yaml。返回的 key 永不打印。"""
    base = getattr(args, "api_base", None) or os.environ.get("FREELMAPI_BASE_URL")
    key = os.environ.get("FREELMAPI_KEY")
    if not base or not key:
        cfg = default_config_path()
        txt = read_text(cfg) if cfg.exists() else ""
        if not base:
            m = re.search(r"base_url:\s*[\"']?(http://(?:127\.0\.0\.1|localhost)[^\s\"']*)", txt)
            base = m.group(1) if m else "http://127.0.0.1:8000/v1"
        if not key:
            m = re.search(r"api_key:\s*[\"']?(freellmapi-[0-9a-f]+)", txt)
            key = m.group(1) if m else ""
    base = base.rstrip("/")
    if not base.endswith("/v1"):
        base += "/v1"
    return base, key


def sem_parse_json(text: str):
    """从模型输出里取 JSON：容忍 ```json 围栏与前后废话。"""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.S)
    i, j = t.find("{"), t.rfind("}")
    if i < 0 or j <= i:
        raise ValueError("输出里没有 JSON 对象")
    # strict=False：模型偶尔在 JSON 字符串里塞裸换行，标准解析器会报 Invalid control character
    return json.loads(t[i:j + 1], strict=False)


_SECRET_PATTERNS = [
    __import__("re").compile(r"(?:sk|rk)-[A-Za-z0-9_-]{20,}"),
    __import__("re").compile(r"ghp_[A-Za-z0-9]{30,}"),
    __import__("re").compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    __import__("re").compile(r"AKIA[0-9A-Z]{16}"),
    __import__("re").compile(r"AIza[0-9A-Za-z_\-]{35}"),
    __import__("re").compile(r"nvapi-[A-Za-z0-9_-]{30,}"),
    __import__("re").compile(r"freellmapi-[0-9a-f]{40,}"),
    __import__("re").compile(r"tp-[a-z0-9]{30,}"),
    __import__("re").compile(r"-----BEGIN [A-Z ]+-----"),
]


def screen_secrets(text: str) -> str:
    """发模型前把凭据形态字符串换成 [REDACTED]。只改发出去的副本，不动磁盘。"""
    for pat in _SECRET_PATTERNS:
        text = pat.sub("[REDACTED]", text)
    return text


def sem_llm_json(base: str, key: str, model: str, system: str, user: str,
                 timeout: int = 90, retries: int = 3, max_tokens: int = 1500):
    """一次 JSON 模式调用。零第三方依赖：urllib。失败重试后抛出，调用方降级为 keep。

    发出去的 system / user 先过 screen_secrets：vault 里的凭据形态字符串不进第三方模型。
    """
    import time
    import urllib.request
    system, user = screen_secrets(system), screen_secrets(user)
    payload = {"model": model,
               "messages": [{"role": "system", "content": system},
                            {"role": "user", "content": user}],
               "temperature": 0, "max_tokens": max_tokens,
               "response_format": {"type": "json_object"}}
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(base + "/chat/completions", data=data,
                                         headers={"Authorization": "Bearer " + key,
                                                  "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = json.loads(r.read().decode("utf-8"))
            content = (body.get("choices") or [{}])[0].get("message", {}).get("content") or ""
            return sem_parse_json(content)
        except Exception as e:      # 429 / 超时 / JSON 坏 → 退避重试
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"LLM 调用失败（{model}）：{last}")


def sem_linkable(target: str, stem: str) -> bool:
    """改链的硬闸门：只有「归一化完全相同」或「一方是另一方的前缀/后缀」才允许。

    语义上的「同一主题」不能交给弱模型拍板：实测它两次把不同类型的页面改成链接 ——
    `[[2026-06-20 Codex 对话汇总]]` → `[[Codex]]`（CLI 参考页），`[[Docker]]` → `[[Docker实践]]`。
    先试过「前后缀 + 长度比」的规则，仍放行「Codex 是 Codex 对话汇总 的前缀」这种所属关系，
    于是收窄到**只做归一化同名**（AI编程 → AI 编程）。同名之外的缺口交给 create 落点页：
    落点页反向列出所有提到它的笔记，比硬猜一个目标安全得多。
    """
    a, b = sem_norm(target), sem_norm(stem)
    return bool(a) and a == b


def sem_resolve_choice(choice: str, cands):
    """把模型给的 target（序号 / 路径 / stem / 链接名）落回候选清单。落不回去返回 None。"""
    if not choice:
        return None
    c = str(choice).strip().strip("[]<>")
    if c.isdigit():
        i = int(c)
        return cands[i - 1] if 1 <= i <= len(cands) else None
    if c in cands:
        return c
    base = c.split("/")[-1]
    if base.endswith(".md"):
        base = base[:-3]
    # 先按链接名（不带目录）精确匹配，再按归一化匹配
    for rel in cands:
        if rel.split("/")[-1] == base:
            return rel
    cn = sem_norm(base)
    for rel in cands:
        if sem_norm(rel.split("/")[-1]) == cn:
            return rel
    return None


def sem_page_content(base, key, model, target, ctx_lines, related, stems):
    """为缺失页生成内容；返回 (content, why)。校验不过返回 (None, 原因)。"""
    ctx = "\n".join(f"- {c}" for c in ctx_lines[:8]) or "（无上下文）"
    rel_list = "\n".join(f"- {r}" for r in related[:10]) or "（无）"
    base_user = (f"缺失页标题：{target}\n\n库内出现它的上下文摘录：\n{ctx}\n\n"
                 f"可引用的已有笔记（只能从这里选 [[链接]]）：\n{rel_list}\n\n"
                 f"今天是 {date.today().isoformat()}。")
    why = "未尝试"
    # 校验不过就带着「哪里不合规」再生成一次：只重试一次，避免把预算烧在不肯改的模型上
    for attempt in range(2):
        user = base_user if attempt == 0 else (
            base_user + f"\n\n上一次输出被校验拒掉了：{why}\n"
                       "请严格按硬性要求重写整篇，尤其是 frontmatter 与链接必须逐项合规。")
        try:
            out = sem_llm_json(base, key, model, SEM_SYS_PAGE, user, max_tokens=2000)
        except Exception as e:
            return None, f"生成失败：{e}", attempt + 1
        content = (out.get("content") or "").strip()
        why = sem_validate_page(content, target, stems)
        if not why:
            return content, "ok", attempt + 1
    return None, why, 2


def sem_validate_page(content: str, own_title: str, stems):
    """新页内容硬校验。任何一条不过就不提案 —— 自动灌进库的空壳页比缺页更糟。

    只靠 prompt 自律不够：实测同一条提示词下，模型会给出空的 `---\n---` frontmatter、
    大写 + 含空格的 tags、以及清单外的自造链接。这些一律在代码里拒掉。
    """
    if len(content) < SEM_CREATE_MIN:
        return f"内容过短（{len(content)} 字）"
    if len(content) > SEM_CREATE_MAX:
        return f"内容过长（{len(content)} 字）"
    m = re.match(r"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n", content, re.S)
    if not m or not m.group(1).strip():
        return "缺 frontmatter（或为空块）"
    fm = m.group(1)
    if not re.search(r"^tags\s*:", fm, re.M):
        return "frontmatter 缺 tags"
    if not re.search(r"^date\s*:", fm, re.M):
        return "frontmatter 缺 date"
    mt = re.search(r"^tags\s*:\s*(.*(?:\n[ \t]+-.*)*)", fm, re.M)
    # 词首必须是字母/数字：块数组的「- 」前缀不能被当成 tag（实测抽到 "-" 直接误杀）
    toks = re.findall(r"[A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9_\-\u4e00-\u9fff]*",
                      mt.group(1) if mt else "")
    if not toks:
        return "tags 为空"
    bad = [t for t in toks if not re.fullmatch(r"[a-z0-9][a-z0-9_\-]*", t)]
    if bad:
        return f"tags 不合规（须全英文小写无空格）：{bad[:3]}"
    body = content[m.end():]
    if not re.search(r"(?m)^#\s+\S", body):
        return "正文缺一级标题"
    links = [x.strip() for x in re.findall(r"\[\[([^\]|#]+)", body)]
    if len(links) < 2:
        return "合法回链少于 2 个"
    stem_set = set(stems)
    unknown = [x for x in links if x.split("/")[-1] not in stem_set]
    if unknown:
        return f"链接指向不存在的笔记：{unknown[:3]}"
    if any(sem_norm(x.split("/")[-1]) == sem_norm(own_title) for x in links):
        return "链接到自己"
    if "待补充" in content or "TODO" in content.upper():
        return "内容含空壳标记"
    return None


SEM_META_STEMS = {"changelog", "log", "index", "_index", "readme", "readme.md"}

# 导航型小节标题：这些小节整段是「指向」而非「解释」，一律不当素材
SEM_NAV_SECTIONS = ("相关", "关联", "参见", "延伸", "参考", "索引", "目录", "导航", "本页")
# 元讨论行：讨论「这个链接该不该建页」而不是解释概念本身
SEM_META_LINE = re.compile(r"空壳页|死链|未解析链接|占位页|待写.{0,8}状态|批量建")


def sem_nav_heading(line: str) -> bool:
    """判断标题是否属于导航型小节（## 🔗 相关页面 / ## 参考 / ## 索引…）。

    判据必须收紧到「短标题」，不能只要含导航词就算 —— 实测 `## 3. 索引参数怎么调（最常踩的坑）`
    会被「包含 索引」误判成导航小节，把 `1. **HNSW 的 M 与 ef_construction**…` 这类真材实料整节吞掉。
    所以：剥掉编号与 emoji 前缀后，要么恰好是导航词，要么是「导航词 + 2 字尾缀」（相关页面/参考链接），
    总长 > 6 一律当正文。
    """
    t = line.lstrip("#").strip()
    t = re.sub(r"^[^\w\u4e00-\u9fff]+", "", t)      # 去 emoji / 符号前缀（🔗）
    t = re.sub(r"^[\d\s、.．]+", "", t)              # 去掉「5. 」编号
    t = re.split(r"[（(]", t)[0].strip()
    if not t:
        return False
    return len(t) <= 6 and any(t.startswith(k) for k in SEM_NAV_SECTIONS)


def sem_collect_mentions(notes, target: str, limit: int = 6):
    """在库内找「提到 target」的原文行。代码抽取、不经模型 —— 摘录天然无幻觉。

    只挑有信息量的行，四道过滤都是实测踩过的坑：

      · 跳过 changelog/log/index 这类流水与索引文件，以及 auto-stub 落点页（摘录的摘录）
      · 跳过「> 关联：[[a]] | [[b]] | [[c]]」式导航行（它只是指向，不解释概念）
      · 跳过导航型小节整段（`## 🔗 相关页面` 下的「- [[注意力机制]] - Transformer 的核心机制」
        长度 34 > 25，旧版短残行规则拦不住，于是成了落点页素材）
      · 跳过元讨论行（含「空壳页 / 死链 / 待写状态」的行在讨论该不该建页，不是解释概念；
        实测会让落点页正文变成「按规范不要建这一页」的自相矛盾）
      · 标题命中时改取该节第一句实质行（`## 5. 注意力机制（Attention）` 这种标题本身被
        `#` 过滤掉，而节内正文不重复概念名 —— 真有内容的一节全被跳过，只剩导航行能收）
    """
    hits, tn = [], sem_norm(target)
    for n in notes:
        if sem_norm(n["stem"]) == tn or n["stem"].lower() in SEM_META_STEMS:
            continue                       # 不摘自己（它还不存在），也不摘流水/索引
        src = read_text(n["path"])
        if sem_is_auto_stub(src):
            continue                       # 不拿落点页当素材：那是摘录的摘录，会自我复读

        cands = []                         # 本篇的候选素材（正文命中行 / 标题命中节的实质句）
        head_hit = None                    # (标题级别, 行号)：当前所在小节标题命中了 target
        sec_nav, in_fence = False, False
        for i, line in enumerate(src.splitlines(), 1):
            s = line.strip()
            if s.startswith("```"):
                in_fence = not in_fence
                continue
            if in_fence:
                continue
            if s.startswith("#"):
                lvl = len(s) - len(s.lstrip("#"))
                if head_hit and lvl <= head_hit[0]:
                    head_hit = None        # 同级或更高的新标题 = 退出该节
                sec_nav = sem_nav_heading(s)
                if target in s and not sec_nav:
                    head_hit = (lvl, i)    # 这一节在讲 target，正文不必重复概念名
                continue                   # 标题行自身不含可摘的叙事
            if head_hit is not None:       # 该节第一句实质行 = 定义 / 步骤
                if s and not s.startswith(("|", ">", "- ", "* ")) and len(s) >= 12:
                    cands.append({"stem": n["stem"], "line": i, "text": s[:180]})
                    head_hit = None
                continue
            if not s or s.startswith("|"):
                continue
            if sec_nav:
                continue                   # 相关/参见/索引小节整段不收
            if SEM_META_LINE.search(s):
                continue                   # 元讨论行：讨论「该不该建页」，不是解释概念
            if s.startswith(">") and s.count("[[") >= 2:
                continue                   # 导航行
            if s.count("[[") >= 3:
                continue                   # 一行塞三个链接的多半是索引/关联栏
            if target in s and 8 <= len(s):
                own = [x.strip() for x in re.findall(r"\[\[([^\]|#]+)", s)]
                if own and len(s) < 25 and all(sem_norm(x.split("/")[-1]) == tn for x in own):
                    continue               # 「- [[Docker]] - 容器技术」这类短残行；长句里的自链有信息量
                cands.append({"stem": n["stem"], "line": i, "text": s[:180]})
                break                      # 每篇只取一处正文命中
        if cands:
            hits.append(max(cands, key=lambda h: len(h["text"])))   # 一篇一条，取信息量大的
    hits.sort(key=lambda h: len(h["text"]), reverse=True)   # 长句信息量更大
    seen, uniq = set(), []                                  # 同一句在文稿与 wiki 页里常有副本
    for h in hits:
        k = re.sub(r"\s+", "", h["text"])[:40]
        if k in seen:
            continue
        seen.add(k)
        uniq.append(h)
    return uniq[:limit]


def sem_render_stub(target: str, mentions, related):
    """提取式落点页：定义由代码给，正文全是库内原文摘录。"""
    lines = ["---", "tags:", "  - concept", "  - auto-stub",
             f"date: {date.today().isoformat()}",
             "generated_by: amk dream-semantic", "---", "",
             f"# {target}", "",
             f"> 自动生成的概念落点页：汇总库内提到「{target}」的 {len(mentions)} 处原文。"
             "正文全部摘自现有笔记、未做改写；需要展开时人工扩写，不要在这里堆推测。", "",
             "## 库内出现", ""]
    for m in mentions:
        lines.append(f"- [[{m['stem']}]]（第 {m['line']} 行）——「{m['text']}」")
    if related:
        lines += ["", "## 相关", ""] + [f"- [[{r}]]" for r in related[:5]]
    return "\n".join(lines) + "\n", len(mentions)


def sem_render_wiki_index(dir_rel: str, intro: str, groups, notes_in_dir):
    """把 LLM 的分组结果渲染成索引页；返回 (markdown, 引用条数)。"""
    stem_of = {n["rel"]: n["stem"] for n in notes_in_dir}
    lines = ["---", "tags:", "  - index", "  - wiki",
             f"date: {date.today().isoformat()}",
             "generated_by: amk dream-semantic", "---", "",
             f"# {Path(dir_rel).name} 索引（自动生成）", "",
             "> 本页由 `amk.py dream-semantic --task wiki` 提案生成，经 `dream-apply --yes` 落盘。"
             "每次重新生成会覆盖，手写内容请放到别的文件。", ""]
    if intro:
        lines += [intro.strip(), ""]
    used = 0
    dir_pref = dir_rel.rstrip("/") + "/"
    for g in groups:
        name = str(g.get("name") or "").strip() or "其他"
        lines += [f"## {name}", ""]
        for it in g.get("items") or []:
            rel = str(it.get("path") or "").strip().strip("[]")
            if rel not in stem_of:
                # 模型常只给文件名（不带目录前缀）或缺 .md：补前缀再匹配一次
                cand = rel if rel.startswith(dir_pref) else dir_pref + rel
                if not cand.endswith(".md"):
                    cand += ".md"
                if cand in stem_of:
                    rel = cand
                else:
                    # 再退一步：按唯一 stem 匹配
                    hits = [k for k, v in stem_of.items() if v == Path(rel).stem]
                    if len(hits) == 1:
                        rel = hits[0]
                    else:
                        continue
            desc = str(it.get("desc") or "").strip().replace("\n", " ")[:80]
            lines.append(f"- [[{stem_of[rel]}]] — {desc}" if desc else f"- [[{stem_of[rel]}]]")
            used += 1
        lines.append("")
    missing = [n["stem"] for n in notes_in_dir if f"[[{n['stem']}]]" not in "\n".join(lines)]
    if missing:
        lines += ["## 未归类", ""] + [f"- [[{m}]]" for m in sorted(missing)] + [""]
    return "\n".join(lines) + "\n", used


def cmd_dream_semantic(args):
    vault = Path(args.vault).expanduser().resolve()
    out_root = Path(args.out).expanduser().resolve()
    tmp_dir = out_root / DREAM_TMP_NAME
    if not vault.exists():
        print(f"vault 不存在：{vault}")
        return 2
    base, key = sem_llm_config(args)
    if not key:
        print("找不到 FreeLLMAPI key：设 FREELMAPI_KEY 或让 config.yaml 里有 freellmapi provider")
        return 2
    skip = set(x.strip() for x in args.skip.split(",") if x.strip()) | SEM_SKIP_DIRS
    model = args.model

    lock = DreamLock(vault)
    if not lock.acquire():
        return 1
    items, counters = [], {"edit": 0, "create": 0, "keep": 0, "error": 0}
    calls = 0
    try:
        notes = sem_index(vault, skip)
        print(f"Phase 1 Index: {len(notes)} 篇笔记 · 网关 {base} · 模型 {model}")

        # ── Phase 2/3 gap：断链 → 候选 → LLM 判断 → 提案
        if args.task in ("gap", "both"):
            broken = sem_broken_links(notes, min_hits=args.min_hits)
            targets = sorted(broken.items(), key=lambda kv: (-kv[1]["count"], kv[0]))
            targets = targets[:args.max_targets]
            print(f"Phase 2 Gap: 断链目标 {len(broken)} 个，本次处理 {len(targets)} 个"
                  f"（min_hits={args.min_hits}）")
            for idx, (tgt, info) in enumerate(targets, 1):
                if calls >= args.max_calls:
                    print(f"  ⚠ 达到调用预算 {args.max_calls}，停止 gap 阶段")
                    break
                cands = sem_candidates(tgt, notes, k=args.top_k)
                ctx = "\n".join(f"- {r['file']}:{r['line']} — {r['ctx']}" for r in info["refs"][:4])
                cand_lines = "\n".join(f"{i}. {c}" for i, c in enumerate(cands, 1)) or "（无）"
                allow_create = args.allow_create and info["count"] >= args.min_create_hits
                user = (f"断链：[[{tgt}]]\n引用 {info['count']} 次。上下文：\n{ctx}\n\n"
                        f"候选（库内真实存在，序号可直接引用）：\n{cand_lines}\n\n"
                        + ("候选为空或都不合适时可以 create。" if allow_create
                           else "本次只允许 link 或 keep，不要 create。"))
                calls += 1
                try:
                    out = sem_llm_json(base, key, model, SEM_SYS_GAP, user, timeout=args.timeout)
                except Exception as e:
                    counters["error"] += 1
                    items.append({"task": "gap", "link_target": tgt, "action": "keep",
                                  "confidence": "low", "reason": f"LLM 失败：{e}",
                                  "refs": info["refs"]})
                    continue
                action = str(out.get("action") or "keep").lower()
                conf = float(out.get("confidence") or 0)
                reason = str(out.get("reason") or "")[:120]
                choice = sem_resolve_choice(out.get("target"), cands) if action == "link" else None

                if action == "link" and choice and conf >= args.min_conf \
                        and sem_linkable(tgt, Path(choice).stem):
                    new_stem = Path(choice).stem
                    full = vault / (choice if choice.endswith(".md") else choice + ".md")
                    if not full.exists():        # 候选必须是真实文件（防模型编路径）
                        full = None
                    for r in info["refs"]:
                        new_raw = f"[[{new_stem}|{r['alias']}]]" if r["alias"] else f"[[{new_stem}]]"
                        if r["raw"] == new_raw or full is None:
                            continue
                        if Path(r["file"]).stem == new_stem:   # 自链接：改了等于链到自己
                            continue
                        # sha 必须取「被改的那个文件」：取候选文件的 sha 等于拿错文件做完整性校验
                        sha = sha256_file(vault / r["file"])
                        items.append({"task": "gap", "link_target": tgt, "action": "edit",
                                      "target": r["file"], "sha": sha, "line": r["line"],
                                      "proposed_edit": {"old": r["raw"], "new": new_raw},
                                      "confidence": "high" if conf >= 0.9 else "medium",
                                      "reason": reason, "llm_target": choice})
                    counters["edit"] += 1
                    print(f"  [{idx}/{len(targets)}] [[{tgt}]] → [[{new_stem}]] ({conf:.2f}) "
                          f"{info['count']} 处")
                elif action == "create" and allow_create:
                    safe = re.sub(r"[^\w\u4e00-\u9fff\- ]+", "", tgt).strip().replace(" ", "-")
                    path = f"{args.create_dir.rstrip('/')}/{safe}.md"
                    if re.search(r"索引|汇总|index|changelog", tgt, re.I):
                        counters["keep"] += 1          # 索引/汇总型页面该放哪，由人决定归属
                        items.append({"task": "gap", "link_target": tgt, "action": "keep",
                                      "confidence": "low",
                                      "reason": "索引/汇总型目标，归属由人决定", "refs": info["refs"]})
                        continue
                    if not safe or (vault / path).exists():
                        counters["keep"] += 1
                        items.append({"task": "gap", "link_target": tgt, "action": "keep",
                                      "confidence": "low",
                                      "reason": f"落点页已存在或名字不可用：{path}",
                                      "refs": info["refs"]})
                        continue
                    if args.llm_page:
                        content, why, used = sem_page_content(
                            base, key, model, tgt, [r["ctx"] for r in info["refs"]],
                            [n["stem"] for n in notes], [n["stem"] for n in notes])
                        calls += used
                    else:
                        mentions = sem_collect_mentions(notes, tgt, limit=6)
                        if len(mentions) < 2:
                            content, why = None, f"库内提到它的原文只有 {len(mentions)} 处，素材不足"
                        else:
                            content, why = sem_render_stub(tgt, mentions, cands[:5])
                            why = "ok"
                    if content:
                        items.append({"task": "gap", "link_target": tgt, "action": "create",
                                      "create_file": {"path": path, "content": content,
                                                      "overwrite": False},
                                      "confidence": "high" if not args.llm_page else "medium",
                                      "reason": reason})
                        counters["create"] += 1
                        print(f"  [{idx}/{len(targets)}] + 新建 {path}（源 {info['count']} 处引用）")
                    else:
                        counters["keep"] += 1
                        items.append({"task": "gap", "link_target": tgt, "action": "keep",
                                      "confidence": "low", "reason": f"create 校验不过：{why}",
                                      "refs": info["refs"]})
                else:
                    counters["keep"] += 1
                    items.append({"task": "gap", "link_target": tgt, "action": "keep",
                                  "confidence": "low" if conf < args.min_conf else "medium",
                                  "reason": reason or "无合适候选", "refs": info["refs"]})

        # ── Phase 4 wiki：为目录生成索引页（记忆表示）
        if args.task in ("wiki", "both"):
            for dir_rel in [d.strip() for d in args.wiki_dirs.split(",") if d.strip()]:
                d = vault / dir_rel
                if not d.exists():
                    print(f"Phase 4 Wiki: 目录不存在，跳过 {dir_rel}")
                    continue
                in_dir = [n for n in notes if n["rel"].startswith(dir_rel.rstrip("/") + "/")]
                if len(in_dir) < args.min_wiki_files:
                    print(f"Phase 4 Wiki: {dir_rel} 只有 {len(in_dir)} 篇，跳过（阈值 {args.min_wiki_files}）")
                    continue
                if calls >= args.max_calls:
                    print(f"  ⚠ 达到调用预算 {args.max_calls}，停止 wiki 阶段")
                    break
                brief = []
                for n in in_dir[:args.max_wiki_files]:
                    body = split_frontmatter(read_text(n["path"]))[1]
                    head = re.sub(r"\s+", " ", body.strip())[:180]
                    brief.append(f"- {n['rel']} :: {head}")
                user = (f"目录：{dir_rel}（{len(in_dir)} 篇）\n\n"
                        + "\n".join(brief)
                        + "\n\n只允许使用上面出现的 path 原文。")
                calls += 1
                try:
                    # max_tokens 给足：reasoning 模型（如 deepseek-flash）在 2500 时常把额度全花在思考上
                    out = sem_llm_json(base, key, model, SEM_SYS_WIKI, user, timeout=args.timeout,
                                       max_tokens=8000)
                except Exception as e:
                    counters["error"] += 1
                    print(f"  ✗ wiki 索引生成失败：{e}")
                    continue
                md, used = sem_render_wiki_index(dir_rel, out.get("intro") or "",
                                                 out.get("groups") or [], in_dir)
                if used < max(2, len(in_dir) // 3):
                    counters["keep"] += 1
                    print(f"  ✗ wiki 索引覆盖不足（{used}/{len(in_dir)}），丢弃")
                    continue
                path = f"{dir_rel.rstrip('/')}/_index.md"
                exists = (vault / path).exists()
                cf = {"path": path, "content": md, "overwrite": bool(exists)}
                if exists:
                    cf["sha"] = sha256_file(vault / path)
                items.append({"task": "wiki", "action": "create", "create_file": cf,
                              "confidence": "high", "reason": f"覆盖 {used}/{len(in_dir)} 篇"})
                counters["create"] += 1
                print(f"Phase 4 Wiki: {path}（{used}/{len(in_dir)} 篇"
                      f"{'，覆盖已有' if exists else ''}）")

        # ── Phase 5 Propose
        for i, it in enumerate(items, 1):
            it["id"] = f"p{i:03d}"
            it["status"] = "pending"
            it["applied_at"] = None
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + os.urandom(2).hex()
        run_dir = out_root / f"{date.today().isoformat()}-{run_id}"
        manifest = {"version": 2, "kind": "semantic", "run_id": run_id,
                    "generated_at": datetime.now().isoformat(timespec="seconds"),
                    "vault": str(vault), "model": model, "base_url": base,
                    "stats": {"notes": len(notes), "llm_calls": calls, **counters},
                    "items": items}
        lines = [f"# dream-semantic 提案 — {date.today().isoformat()}", "",
                 f"- run: `{run_id}` · 模型 `{model}` · LLM 调用 {calls} 次",
                 f"- vault: `{vault}`",
                 f"- edit **{counters['edit']}** · create **{counters['create']}** · "
                 f"keep **{counters['keep']}** · error **{counters['error']}**", "",
                 "> 本目录只含提案。写入 L1 必须 `amk.py dream-apply <run-dir> --yes`。",
                 "> 语义判断来自 LLM，**逐条看 reason 再勾选**；keep 条目不需要处理。", ""]
        edits = [it for it in items if it["action"] == "edit"]
        creates = [it for it in items if it["action"] == "create"]
        keeps = [it for it in items if it["action"] == "keep"]
        if edits:
            lines += ["## 改链提案", "", "| id | 断链 | 改为 | 文件 | 行 | 理由 |", "|---|---|---|---|---|---|"]
            for it in edits:
                lines.append(f"| {it['id']} | `[[{it['link_target']}]]` | "
                             f"`{it['proposed_edit']['new']}` | `{it['target']}` | "
                             f"{it.get('line', '')} | {it['reason']} |")
            lines.append("")
        if creates:
            lines += ["## 新建 / 覆盖提案", "", "| id | 路径 | 理由 |", "|---|---|---|"]
            for it in creates:
                lines.append(f"| {it['id']} | `{it['create_file']['path']}` "
                             f"({'覆盖' if it['create_file'].get('overwrite') else '新建'}) | {it['reason']} |")
            lines.append("")
        if keeps:
            lines += ["## keep（不提案，仅供人工扫一眼）", "",
                      "| 链接 | 次数 | 理由 |", "|---|---|---|"]
            for it in keeps:
                n = it["refs"][0]["file"].count("/") if it.get("refs") else 0
                lines.append(f"| `[[{it['link_target']}]]` | "
                             f"{len(it.get('refs') or [])}{'+' if n else ''} | {it['reason']} |")
            lines.append("")
        text_md = "\n".join(lines)
        if args.dry_run:
            print(text_md)
            print(f"\n[dry-run] 未写文件。将写入：{run_dir}")
        else:
            dream_safe_write(run_dir / "manifest.json",
                             json.dumps(manifest, ensure_ascii=False, indent=2), tmp_dir)
            dream_safe_write(run_dir / "proposal.md", text_md, tmp_dir)
            print(f"✔ 提案已写入 {run_dir}")
            print(f"  edit {counters['edit']} · create {counters['create']} · "
                  f"keep {counters['keep']} · error {counters['error']} · 调用 {calls} 次")
        return 0
    finally:
        lock.release()


# ---------------------------------------------------------------- dream-conflicts（语义矛盾检测）
#
# 待办 3 的落地：同主语、不同值 → 候选对（纯代码聚类）→ LLM 只回答
# 「同一实体吗？冲突、同义、还是碰巧同名（distinct）？哪条更新？」
# → conflict 提案（frozen）等人裁决，**不产 proposed_edit，dream-apply 不会动它**。
#
# 依据（2026-12 社区）：MemStrata —— staleness 判定必须结构化（subject, relation）；
# STALE —— 隐式冲突不能只靠模型，所以候选由代码给；hermes-dreaming —— 数字不同
# 是「可能更新（conflicts）」而不是重复。

CONFLICT_SYS = (
    "你在检查个人知识库里的两条陈述是否互相矛盾。两条各带文件、行号、原文与 verified 日期。\n"
    "只回答一个 JSON：{\"relation\":\"conflict|same|distinct\",\"newer\":\"a|b|unknown\",\"reason\":\"≤50字\"}\n"
    "规则：\n"
    "- conflict：说的是同一实体、同一属性，但值不同（如一边 MySQL 一边 PostgreSQL）。\n"
    "- same：意思一样，只是措辞/格式不同。\n"
    "- distinct：其实是不同实体或不同属性，只是字面主语撞了（两个不同的服务都写「端口」）。\n"
    "- newer：conflict 时哪条更像当前状态（看日期/措辞），判不出写 unknown。"
)

# 跨笔记同名主语最常见于表头/泛称 → 不参与配对（否则候选全是噪声）
CONFLICT_GENERIC_SUBJECTS = {
    "项", "值", "内容", "状态", "类型", "用途", "项目", "现状", "特点", "指标", "备注", "说明",
    "文件", "工具", "模型", "版本", "端口", "有效期", "provider名称", "baseurl", "安装位置",
    "操作系统", "cpu", "内存", "gpu", "显存占用", "生成速度", "速度",
    "apikey", "dns", "型号", "实测", "插件", "格式", "组件", "入口", "注意",
}

_CONFLICT_BOLD_RE = re.compile(r"^[-*]?\s*\*\*([^*：:]{2,24})\*\*\s*[：:]\s*(.+?)\s*$")


def conflict_extract_claims(vault: Path, rel_dirs):
    """从若干目录的笔记里抽「主语-值」声明。

    两个来源（都要求主语是行内可见的、≥2 字、非泛称）：
      1) 两列表格行  | 主语 | 值 |
      2) 粗体字段行  - **主语**：值
    返回 [{file,line,subject,value,nsubj,nvalue,raw,verified}]
    """
    out = []
    for rel_dir in rel_dirs:
        d = vault / rel_dir
        if not d.exists():
            continue
        for p in sorted(d.rglob("*.md")):
            rel = p.relative_to(vault).as_posix()
            text = read_text(p)
            fm, body = split_frontmatter(text)
            m = re.search(r"^verified:\s*(\d{4}-\d{2}-\d{2})", fm or "", re.M)
            verified = m.group(1) if m else ""
            for i, line in enumerate(body.split("\n"), 1):
                s = line.strip()
                pairs = []
                if s.startswith("|") and s.endswith("|"):
                    cells = [c.strip() for c in s.strip("|").split("|")]
                    if len(cells) == 2 and cells[0] and cells[1] \
                            and not set(cells[0]) <= set("-: "):
                        pairs.append((cells[0], cells[1]))
                else:
                    m2 = _CONFLICT_BOLD_RE.match(s)
                    if m2:
                        pairs.append((m2.group(1).strip(), m2.group(2).strip()))
                for subj, val in pairs:
                    val_clean = val.strip().strip("`").strip()
                    if not subj or not val_clean:
                        continue
                    nsubj = sem_norm(subj)
                    if len(nsubj) < 2 or nsubj in CONFLICT_GENERIC_SUBJECTS:
                        continue
                    out.append({"file": rel, "line": i, "subject": subj,
                                "value": val_clean[:120], "nsubj": nsubj,
                                "nvalue": sem_norm(val_clean),
                                "raw": s[:200], "verified": verified})
    return out


def conflict_candidate_pairs(claims, max_pairs: int = 25):
    """同 nsubj、不同 nvalue、来自不同文件 → 候选对（排序稳定）。"""
    from itertools import combinations
    by = {}
    for c in claims:
        by.setdefault(c["nsubj"], []).append(c)
    pairs = []
    for nsubj, cs in sorted(by.items()):
        for a, b in combinations(cs, 2):
            if a["file"] == b["file"]:
                continue            # 同一篇内部的自相矛盾不在此列（留给人工读）
            if a["nvalue"] == b["nvalue"]:
                continue
            pairs.append({"subject": a["subject"], "nsubj": nsubj, "a": a, "b": b})
    pairs.sort(key=lambda p: (p["nsubj"], p["a"]["file"], p["b"]["file"]))
    return pairs[:max_pairs]


def cmd_dream_conflicts(args):
    vault = Path(args.vault).expanduser().resolve()
    out_root = Path(args.out).expanduser().resolve()
    tmp_dir = out_root / DREAM_TMP_NAME
    if not vault.exists():
        print(f"vault 不存在：{vault}")
        return 2
    base, key = sem_llm_config(args)
    if not key:
        print("找不到 FreeLLMAPI key：设 FREELMAPI_KEY 或让 config.yaml 里有 freellmapi provider")
        return 2
    rel_dirs = [x.strip() for x in args.dirs.split(",") if x.strip()]
    model = args.model
    lock = DreamLock(vault)
    if not lock.acquire():
        return 1
    items, counters = [], {"conflict": 0, "same": 0, "distinct": 0, "error": 0}
    calls = 0
    try:
        claims = conflict_extract_claims(vault, rel_dirs)
        pairs = conflict_candidate_pairs(claims, args.max_pairs)
        print(f"Phase 1 Claims: {len(claims)} 条声明 · 候选对 {len(pairs)}（限定 {args.max_pairs}）"
              f" · 网关 {base} · 模型 {model}")
        for idx, pr in enumerate(pairs, 1):
            a, b = pr["a"], pr["b"]
            user = (f"主语：{pr['subject']}\n\n"
                    f"A: file={a['file']} line={a['line']} verified={a['verified']}\n"
                    f"   原文：{a['raw']}\n\n"
                    f"B: file={b['file']} line={b['line']} verified={b['verified']}\n"
                    f"   原文：{b['raw']}\n\n"
                    "这两条对同一个事物是否矛盾？")
            calls += 1
            try:
                out = sem_llm_json(base, key, model, CONFLICT_SYS, user,
                                   timeout=args.timeout, max_tokens=3000)
            except Exception as e:
                counters["error"] += 1
                items.append({"task": "conflict", "subject": pr["subject"],
                              "action": "keep", "pair": [a["file"], b["file"]],
                              "confidence": "low", "reason": f"LLM 失败：{e}"})
                continue
            rel = str(out.get("relation") or "").strip().lower()
            newer = str(out.get("newer") or "unknown").strip().lower()
            reason = str(out.get("reason") or "")[:120]
            if rel not in ("conflict", "same", "distinct"):
                rel = "distinct"
            if rel != "conflict":
                counters[rel] += 1
                items.append({"task": "conflict", "subject": pr["subject"], "action": "keep",
                              "pair": [a["file"], b["file"]], "confidence": "low",
                              "relation": rel, "reason": reason or rel})
                continue
            if newer not in ("a", "b"):
                newer = "unknown"
            counters["conflict"] += 1
            items.append({
                "task": "conflict", "action": "conflict", "state": "frozen",
                "subject": pr["subject"], "pair": [a["file"], b["file"]],
                "claims": [
                    {"side": "a", "file": a["file"], "line": a["line"],
                     "text": a["value"], "raw": a["raw"], "verified": a["verified"]},
                    {"side": "b", "file": b["file"], "line": b["line"],
                     "text": b["value"], "raw": b["raw"], "verified": b["verified"]},
                ],
                "newer": newer, "confidence": "medium", "reason": reason,
            })
            print(f"  [{idx}/{len(pairs)}] ⚠ conflict: {a['file']}:{a['line']} vs "
                  f"{b['file']}:{b['line']}（{pr['subject']}，newer={newer}）")

        for i, it in enumerate(items, 1):
            it["id"] = f"p{i:03d}"
            it["status"] = "frozen" if it.get("action") == "conflict" else "keep"
            it["applied_at"] = None
        run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + os.urandom(2).hex()
        run_dir = out_root / f"{date.today().isoformat()}-{run_id}"
        manifest = {"version": 2, "kind": "conflicts", "run_id": run_id,
                    "generated_at": datetime.now().isoformat(timespec="seconds"),
                    "vault": str(vault), "model": model, "base_url": base,
                    "stats": {"claims": len(claims), "pairs": len(pairs),
                              "llm_calls": calls, **counters},
                    "items": items}
        lines = [f"# dream-conflicts 提案 — {date.today().isoformat()}", "",
                 f"- run: `{run_id}` · 模型 `{model}` · LLM 调用 {calls} 次",
                 f"- vault: `{vault}`",
                 f"- 声明 {len(claims)} 条 · 候选对 {len(pairs)} · conflict **{counters['conflict']}** · "
                 f"same {counters['same']} · distinct {counters['distinct']} · error {counters['error']}", "",
                 "> 本目录只含提案，**不修改任何 L1 文件**。冲突是冻结的（frozen），需人工裁决后改笔记；",
                 "> `dream-apply` 不会动 conflict 条目（它只认 proposed_edit / create_file）。", ""]
        confs = [it for it in items if it.get("action") == "conflict"]
        if confs:
            lines += ["## 待裁决冲突（frozen）", "",
                      "| id | 主语 | A | B | 更新 | 说明 |", "|---|---|---|---|---|---|"]
            for it in confs:
                ca, cb = it["claims"]
                newer = it.get("newer") or "unknown"
                lines.append(f"| {it['id']} | {it['subject']} | `{ca['file']}:{ca['line']}` "
                             f"{ca['text'][:40]} | `{cb['file']}:{cb['line']}` {cb['text'][:40]} | "
                             f"{newer} | {it['reason']} |")
            lines.append("")
        keeps = [it for it in items if it.get("action") == "keep"]
        if keeps:
            lines += ["## 已判为同义 / 不同实体（keep）", "",
                      "| 主语 | 对 | 判定 | 理由 |", "|---|---|---|---|"]
            for it in keeps:
                lines.append(f"| {it['subject']} | `{it['pair'][0]}` vs `{it['pair'][1]}` | "
                             f"{it.get('relation', '')} | {it['reason']} |")
            lines.append("")
        text_md = "\n".join(lines)
        if args.dry_run:
            print(text_md)
            print(f"\n[dry-run] 未写文件。将写入：{run_dir}")
        else:
            dream_safe_write(run_dir / "manifest.json",
                             json.dumps(manifest, ensure_ascii=False, indent=2), tmp_dir)
            dream_safe_write(run_dir / "proposal.md", text_md, tmp_dir)
            print(f"✔ 提案已写入 {run_dir}")
            print(f"  conflict {counters['conflict']} · same {counters['same']} · "
                  f"distinct {counters['distinct']} · error {counters['error']} · 调用 {calls} 次")
        return 0
    finally:
        lock.release()


# ---------------------------------------------------------------- stamp
#
# 「谁、哪天、用什么模型改的」写进 frontmatter，不写文件末尾。依据：
#   1) 检索上两者无差别 —— qmd 索引整篇原文（含 frontmatter），实测加 3 行后
#      vsearch top1：长文 65%→65%、短文 81%→82%，排名全同
#   2) 管理上末尾已经裂成 4 种格式（*最后更新：*、*最后更新: *、*创建：X | 最后更新：Y*、
#      > 最后更新: X | 总文件数: N），脚本没法统一读；frontmatter 改的是键，永远一行
#   3) author: 在库里已被占用（25 篇，抖音原作者：小白debug / 玄离199…），写入者用 updated_by
#
# 只用替换式写入：已有键就换值，没有才追加。绝不往文件末尾追加第二行。

STAMP_DEFAULT_BY = "agent"
STAMP_KEYS = ("updated", "updated_by", "model")


def _fm_set(fm: str, key: str, value: str) -> str:
    """frontmatter 里设置 key: value。存在则替换（连同块标量的缩进行），否则追加。"""
    lines = fm.splitlines()
    pat = re.compile(rf"^{re.escape(key)}[ \t]*:")
    for i, l in enumerate(lines):
        if not pat.match(l):
            continue
        j = i + 1
        while j < len(lines) and lines[j].strip() and lines[j][:1] in (" ", "\t"):
            j += 1
        lines[i:j] = [f"{key}: {value}"]
        return "\n".join(lines)
    lines.append(f"{key}: {value}")
    return "\n".join(lines)


def _write_keep_eol(p: Path, text: str) -> None:
    """保留原行尾：整篇转 LF 会把「改一个字段」显示成全文 diff。"""
    raw = p.read_bytes()
    eol = "\r\n" if b"\r\n" in raw else "\n"
    tmp = p.with_suffix(p.suffix + f".{os.getpid()}.tmp")
    tmp.write_bytes(text.replace("\r\n", "\n").replace("\n", eol).encode("utf-8"))
    os.replace(tmp, p)


def stamp_file(p: Path, by: str, model: str = None, day: str = None, dry: bool = False):
    """写 updated / updated_by / model。返回 (状态, 文件)。

    状态：stamped（已改）/ unchanged（本来就是这样）/ no-frontmatter（跳过）/ missing
    没有 frontmatter 的文件不擅自造一个 —— 那会把正文首行弄成 YAML。
    """
    if not p.exists():
        return "missing", p
    text = read_text(p)
    fm, body = split_frontmatter(text)
    if fm is None:
        return "no-frontmatter", p
    day = day or date.today().isoformat()
    new_fm = _fm_set(fm, "updated", day)
    new_fm = _fm_set(new_fm, "updated_by", by)
    if model:
        new_fm = _fm_set(new_fm, "model", model)
    if new_fm.strip() == fm.strip():
        return "unchanged", p
    new_text = f"---\n{new_fm}\n---\n{body}"
    if new_text == text:
        return "unchanged", p
    if not dry:
        _write_keep_eol(p, new_text)
    return "stamped", p


def _stamp_targets(vault: Path, files_arg: str):
    targets = []
    for f in [x.strip() for x in (files_arg or "").split(",") if x.strip()]:
        try:
            p = _inside_vault(vault, f)   # --files 传 ../ 或绝对路径时拦住，别改库外文件
        except RuntimeError as e:
            print(f"跳过：{e}", file=sys.stderr)
            continue
        if p.is_dir():
            targets += sorted(p.rglob("*.md"))
        else:
            targets.append(p)
    return targets


def cmd_stamp(args):
    vault = Path(args.vault).expanduser().resolve()
    if not vault.exists():
        print(f"vault 不存在：{vault}")
        return 2
    targets = _stamp_targets(vault, args.files)
    if not targets:
        print("没有目标文件（--files 支持逗号分隔的文件或目录）")
        return 2
    counters = {"stamped": 0, "unchanged": 0, "no-frontmatter": 0, "missing": 0}
    for p in targets:
        st, _ = stamp_file(p, args.by, args.model, args.date, dry=args.dry_run)
        counters[st] += 1
        try:
            rel = p.relative_to(vault).as_posix()
        except ValueError:
            rel = str(p)
        if st == "stamped":
            print(f"  ✔ {rel}  updated={args.date or date.today().isoformat()} "
                  f"updated_by={args.by}" + (f" model={args.model}" if args.model else ""))
        elif st in ("no-frontmatter", "missing"):
            print(f"  - 跳过（{st}）：{rel}")
    mode = "dry-run" if args.dry_run else "写入"
    print(f"[{mode}] {len(targets)} 个文件：盖章 {counters['stamped']} · "
          f"未变 {counters['unchanged']} · 无 frontmatter {counters['no-frontmatter']} · "
          f"不存在 {counters['missing']}")
    return 0


# ---------------------------------------------------------------- refresh-index
#
# 索引/说明型文件（README / index / reports/README）里的统计数字，手写必然过期：
# README 写于 2026-11-07，一个月后概念页 30→45、对话记录 120→166、全库 273→364 全错，
# 而没人会主动去核对。解法不是「记得更新」，是把数字关进标记块、由脚本现算现写：
#
#   <!-- AUTO:STATS:BEGIN -->     统计表（目录 → 篇数）
#   <!-- AUTO:COUNT:BEGIN dir=x -->  单行数量（reports/README 的「当前数量」）
#
# 块外的人工说明（标签规范、归档策略、变更要点）一个字都不碰。块内被重写。
# 判断是否过期看 `refresh-index --check`（退出码 1 = 有块与实测不符），lint 也会报 E_AUTO_STALE。

AUTO_BLOCK_RE = re.compile(
    r"<!-- AUTO:(?P<kind>[A-Z]+):BEGIN(?P<args>[^\n]*?)-->(?P<body>.*?)<!-- AUTO:(?P=kind):END -->",
    re.S)

AUTO_SKIP_DIRS = {"archive", ".obsidian", ".git", "node_modules", "dream-output", ".trash"}


def _auto_args(s: str):
    out = {}
    for m in re.finditer(r"(\w+)=([^\s]+)", s or ""):
        out[m.group(1)] = m.group(2)
    return out


def _count_md(root: Path) -> int:
    n = 0
    for p in root.rglob("*.md"):
        rel = p.relative_to(root)
        if any(part in AUTO_SKIP_DIRS or part.startswith(".") for part in rel.parts):
            continue
        n += 1
    return n


def _vault_counts(vault: Path):
    """{(相对路径): 篇数} + 根目录 md 数 + archive 数。口径：按目录，不按语义分类。"""
    dirs, root_md = [], 0
    for p in sorted(vault.iterdir()):
        if not p.is_dir() or p.name in AUTO_SKIP_DIRS or p.name.startswith("."):
            continue
        if p.name == "wiki":
            sub_total = 0                      # 只累加 wiki 子目录；用全表 sum 会连别的目录一起减（实测 -111）
            for sub in sorted(p.iterdir()):
                if sub.is_dir() and not sub.name.startswith("."):
                    n = _count_md(sub)
                    if n:
                        dirs.append((f"wiki/{sub.name}", n))
                        sub_total += n
            rest = _count_md(p) - sub_total
            if rest:
                dirs.append(("wiki（其他）", rest))
        else:
            n = _count_md(p)
            if n:
                dirs.append((p.name, n))
    root_md = len([q for q in vault.glob("*.md")])
    archive = _count_md(vault / "archive") if (vault / "archive").exists() else 0
    return dirs, root_md, archive


def _render_auto(kind: str, args, vault: Path) -> str:
    if kind == "STATS":
        dirs, root_md, archive = _vault_counts(vault)
        total = sum(n for _, n in dirs) + root_md
        lines = [f"_统计时间：{datetime.now().strftime('%Y-%m-%d %H:%M')} · 口径：按目录数 `*.md`，"
                 f"不含 `archive/` 与点目录_", "",
                 "| 目录 | 篇数 |", "|---|---|"]
        for name, n in dirs:
            lines.append(f"| `{name}/` | {n} |")
        if root_md:
            lines.append(f"| 根目录 `*.md` | {root_md} |")
        lines += [f"| **合计（不含 archive）** | **{total}** |",
                  f"| `archive/`（不参与检索） | {archive} |",
                  f"| **全库** | **{total + archive}** |", "",
                  "> qmd 索引文件数不等于上表：collection 会忽略 `对话记录/`、`reports/`、"
                  "`archive/`、`templates/`、`scripts/`。用 `qmd status` 现查，不要抄这里的数。"]
        return "\n".join(lines)
    if kind == "COUNT":
        d = _auto_args(args).get("dir")
        if d and d != "all":
            n = _count_md(vault / d) if (vault / d).exists() else 0
            label = f"`{d}/` 下"
        else:
            dirs, root_md, _ = _vault_counts(vault)
            n = sum(x for _, x in dirs) + root_md
            label = "全库（不含 archive）"
        # 只输出值：前缀「当前数量：」由文件里的文字提供，重复写会变成「当前数量：当前数量：…」
        return f"{label} **{n}** 篇（{date.today().isoformat()} 脚本统计）"
    return ""


def _fill_auto_blocks(text: str, vault: Path):
    """返回 (新文本, 改动数, 块清单[(kind, args, 旧body, 新body)])。"""
    changes, report = [], []

    def repl(m):
        kind, args = m.group("kind"), m.group("args")
        new_body = _render_auto(kind, args, vault)
        if not new_body:
            return m.group(0)
        old_body = m.group("body").strip("\n")
        report.append((kind, args.strip(), old_body, new_body))
        # 「统计时间」每次生成都不同：比对时剔除，否则 --check 永远报过期
        stable = lambda s: re.sub(r"^_统计时间：.*$", "", s, flags=re.M).strip()
        if stable(old_body) == stable(new_body):
            return m.group(0)
        changes.append(kind)
        return (f"<!-- AUTO:{kind}:BEGIN{args}-->\n{new_body}\n<!-- AUTO:{kind}:END -->")

    return AUTO_BLOCK_RE.sub(repl, text), len(changes), report


def _auto_targets(vault: Path, files_arg: str):
    names = [x.strip() for x in (files_arg or "").split(",") if x.strip()]
    if not names:
        names = ["README.md", "index.md", "reports/README.md"]
    out = []
    for n in names:
        p = vault / n
        if p.exists():
            out.append(p)
    return out


def cmd_refresh_index(args):
    vault = Path(args.vault).expanduser().resolve()
    if not vault.exists():
        print(f"vault 不存在：{vault}")
        return 2
    targets = _auto_targets(vault, args.files)
    if not targets:
        print("没有可处理的目标文件")
        return 2
    stale, missing, touched = [], [], 0
    for p in targets:
        text = read_text(p)
        if not AUTO_BLOCK_RE.search(text):
            missing.append(p.relative_to(vault).as_posix())
            continue
        new_text, n, _ = _fill_auto_blocks(text, vault)
        if n:
            stale.append(p.relative_to(vault).as_posix())
            if args.write:
                _write_keep_eol(p, new_text)   # 保留原行尾，避免全文 diff
                touched += 1
    mode = "写入" if args.write else "检查"
    print(f"[{mode}] 扫描 {len(targets)} 个文件：过期 {len(stale)} · 无标记块 {len(missing)}")
    for s in stale:
        print(f"  {'✔ 已刷新' if args.write else '✘ 过期'}  {s}")
    for m in missing:
        print(f"  - 无 AUTO 块（跳过，需先手工插入标记）：{m}")
    if args.write:
        print(f"\n改了 {touched} 个文件。块外内容未动。")
        return 0
    return 1 if stale else 0

# ---------------------------------------------------------------- verify（C 方案：状态实测）
#
# 与 dream 的分工（2026-12-08 拍板）：
#   dream  = 离线读历史会话，一次都不碰系统
#   verify = 此刻实测本机状态，只产 runtime-<date>.md，不进 manifest、不产 proposed_edit
#
# 分开的理由：dream 的痕迹只在 state.db（只读）。把外部命令塞进 dream，
# 攻击面就从「读数据库」扩到「跑 shell」—— 一篇被污染的笔记就能变成 RCE 的入口。
#
# 不可破的四条：
#   1. 白名单在代码里写死（下面四个 probe_* 函数），绝不把 note 正文当命令字符串执行。
#   2. note 只提供「参数」：端口必须纯数字、命令名过 _SAFE_ARG_RE、路径过盘符/POSIX 前缀，
#      且一律以 argv 列表传 subprocess（shell=False）。
#   3. 每条外部命令带超时 + 输出上限：一条 netstat 挂住不能拖死整个 verify。
#   4. 输出走 dream_safe_write()，保住「整个工具只有一条写路径」。

RUNTIME_PROBE_TIMEOUT = 5          # 单条外部命令超时（秒）
RUNTIME_OUT_BYTES = 1 << 19        # 512 KiB 输出上限（netstat -ano 全量约 20-60 KiB）
RUNTIME_EXCERPT = 160              # 报告里单条证据的最大长度

# 参数白名单：命令名要落进 _SAFE_ARG_RE；路径允许空格/中文（项目目录就带空格），
# 但仍禁止 shell 元字符 —— 即使我们从不 shell=True，双保险不能省。
_SAFE_ARG_RE = re.compile(r"^[A-Za-z0-9._\\/:\-]+$")
_SAFE_PATH_RE = re.compile("^[^`\"'|&;<>$\\x00-\\x1f*?]+$")
_WIN_ABS_RE = re.compile(r"[A-Za-z]:[\\/][^`'\"|)（），。；;]*")
_POSIX_ABS_RE = re.compile(r"(?<![\w/])/(?:usr|opt|etc|var|home|srv|root|bin|sbin|tmp)/[^`'\"|)（），。；;]*")
_CFG_EXT_RE = re.compile(r"\.(?:ya?ml|json|toml|ini|conf|cfg|properties)$", re.I)

_RT_NEG = re.compile(r"不存在|不再存在|已经没了|已(?:经)?(?:被)?(?:删除|卸载|移除|失效|清理|废弃)")
_RT_SAMPLE = re.compile(r"示例|例如|假设|比如|如:|如：|示意|形如|实测案例|误报|假阳|教训|旧版|占位")
_LOCAL_PORT_CUE = re.compile(
    r"监听|LISTEN|本机|本地|在跑|运行中|已启动|正在运行|127\.0\.0\.1|0\.0\.0\.0|localhost", re.I)
# 「<PORT> 无 LISTENING（没跑）」是在说「它没在跑」，不是「它在跑」的声明。
# 当成声明会报「端口未监听」，等于把笔记里的排障记录当故障。
_PORT_NEG = re.compile(r"无\s*LISTEN|未监听|没有监听|不在听|没在跑|已停止|已关闭|已退出|已挂")
# 命令声明必须是声明式措辞。只要求「整行出现『命令』」会把
# `SELECT ... FROM` / `npm install -g` / `Loading plugin` 全当成命令名
# （实测真库 25 条不一致里 22 条是这种，噪声直接盖掉信号）。
_CMD_DECL = re.compile(
    r"`([A-Za-z0-9][A-Za-z0-9._\-]{1,40})`\s*(?:命令|CLI|可执行文件?)?\s*"
    r"(?:已安装|可用|在\s*PATH|可直接运行|能直接跑)")


def _host_flavor() -> str:
    """本机路径形式：windows → 只认盘符路径；否则只认 POSIX 路径。

    跨平台的路径一律跳过（实测：Windows 上把 `/usr/local/bin/mihomo` 当路径探测，
    29 篇里所有描述云主机的路径都会变成假阳性 —— 它们是「另一台机器」的事实）。
    """
    return "windows" if os.name == "nt" else "posix"


def _run_probe(argv, timeout=RUNTIME_PROBE_TIMEOUT):
    """跑白名单命令，返回 (returncode|None, 文本输出, 错误说明)。永不抛异常。"""
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000      # CREATE_NO_WINDOW：不弹黑框
    try:
        p = subprocess.run(argv, capture_output=True, timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        return None, "", f"超时 {timeout}s"
    except (OSError, ValueError) as e:
        return None, "", f"无法执行：{e}"
    buf = (p.stdout or b"") + (p.stderr or b"")
    text = buf[:RUNTIME_OUT_BYTES].decode("utf-8", "replace")
    return p.returncode, text, "" if p.returncode == 0 else f"退出码 {p.returncode}"


# ---- C1 路径存在性 -------------------------------------------------

def probe_path(path_str: str):
    if not _SAFE_PATH_RE.match(path_str or ""):
        return None, "路径含 shell 元字符，跳过"
    if os.name == "nt":
        # 盘符不可用（外接盘没挂载）≠ 路径被删。混在一起会把「插着移动硬盘时的笔记」
        # 全报成失效（实测 E: 盘未挂载时 UsbEAm 路径被判不存在）。
        m = re.match(r"^([A-Za-z]):", path_str)
        if m and not Path(f"{m.group(1)}:/").exists():
            return None, f"盘符 {m.group(1)}: 当前不可用（外接盘未挂载/已移除）"
    try:
        p = Path(path_str)
        if p.exists():
            return True, "目录存在" if p.is_dir() else "文件存在"
        return False, "路径不存在"
    except OSError as e:
        return None, f"探测失败：{e}"


# ---- C2 命令可用性 -------------------------------------------------

def probe_command(name: str):
    if not _SAFE_ARG_RE.match(name or "") or "/" in name or "\\" in name:
        return None, "不是合法命令名，跳过"
    hit = shutil.which(name)
    if hit:
        return True, f"在 PATH：{hit}"
    return False, f"{name} 不在 PATH"


# ---- C3 端口实况 ---------------------------------------------------

def probe_port_listen(port):
    try:
        n = int(str(port).strip())
    except (TypeError, ValueError):
        return None, "端口不是数字"
    if not (1 <= n <= 65535):
        return None, "端口越界"
    pat = re.compile(rf"[:\]]{n}\s+\S+\s+LISTEN", re.I)
    if os.name == "nt":
        rc, out, err = _run_probe(["netstat", "-ano", "-p", "TCP"])
        if rc is None:
            return None, err
        hits = [ln.strip() for ln in out.splitlines() if pat.search(ln)]
        if hits:
            return True, hits[0][:RUNTIME_EXCERPT]
        rc2, out2, _ = _run_probe(["netstat", "-ano", "-p", "UDP"])
        hits2 = [ln.strip() for ln in out2.splitlines() if re.search(rf"[:\]]{n}\s+\S+\s+[*\d]", ln)]
        if hits2:
            return True, "UDP " + hits2[0][:RUNTIME_EXCERPT]
        return False, f"TCP/UDP {n} 无监听"
    rc, out, err = _run_probe(["ss", "-lntu"])
    if rc is None:
        rc, out, err = _run_probe(["netstat", "-lntu"])
    if rc is None:
        return None, err
    hits = [ln.strip() for ln in out.splitlines() if re.search(rf"[:\]]{n}\s", ln)]
    if hits:
        return True, hits[0][:RUNTIME_EXCERPT]
    return False, f"TCP/UDP {n} 无监听"


# ---- C4 配置值 -----------------------------------------------------

def probe_config_value(cfg_path: str, key: str, claimed: str):
    p = Path(cfg_path)
    if not p.exists():
        return None, f"配置文件不存在：{cfg_path}"
    try:
        text = read_text(p)[:200000]
    except (OSError, UnicodeDecodeError) as e:
        return None, f"读取失败：{e}"
    m = re.search(rf"(?mi)^\s*[\"']?{re.escape(key)}[\"']?\s*[:=]\s*(.+?)\s*$", text)
    if not m:
        return None, f"文件里找不到键 {key}"
    actual = re.split(r"\s+#", m.group(1).strip().strip("\"'"))[0].strip()
    ok = actual.lower() == (claimed or "").strip().strip("\"'").lower()
    return ok, f"实际 {key} = {actual}"


# ---- 声明抽取（只认反引号里的 token）-------------------------------

def extract_runtime_claims(body: str, note_stem: str = None):
    """抽「可实测」的 C 类声明。返回 [{kind, arg, text, line, expect}]。

    只认反引号包住的 token：散文里的路径十有八九是举例，硬抽会把报告淹掉，
    而报告一旦噪声大过信号，人就不看了 —— 等于零。
    """
    host = _host_flavor()
    port_claims = {}
    for c in extract_claims(body, note_stem):
        if c["key"] == "端口":
            port_claims.setdefault(c["line"], c)

    out, seen = [], {}

    def add(kind, arg, text, line, expect=True, skip=None):
        r"""同一 (kind, arg) 只探测一次，但把其它引用位置记进 also。

        实测踩到：`<APP_DIR>\启动代理.bat` 在一篇 560 行的笔记里出现 2 次，
        去重后只报首次那行 —— 人工按报告改完，第二处还是失效的。这是漏报。
        """
        k = (kind, str(arg))
        if k in seen:
            first = seen[k]
            if line not in first["also"] and line != first["line"]:
                first["also"].append(line)
            return
        item = {"kind": kind, "arg": arg, "text": text, "line": line,
                "expect": expect, "skip": skip, "also": []}
        seen[k] = item
        out.append(item)

    for i, line in enumerate(body.split("\n"), 1):
        if _RT_SAMPLE.search(line):
            continue                                   # 「例如 `D:\<PATH>`」不是真事实
        cfgm = None                                    # 本行的配置文件（供 C4 用）

        for m in re.finditer(r"`([^`\n]{3,240})`", line):
            tok = m.group(1).strip()
            # 否定要按 token 判，不能按整行：
            # 「`agent-memory-kit`（校正，原记 `~/projects/` 不存在）」里「不存在」说的是别的路径，
            # 行级判定会把这条真事实判成「声称已移除」→ 误报（实测踩到）。
            neg = bool(_RT_NEG.search(line[max(0, m.start() - 10): m.end() + 25]))
            # 路径 token 里允许空格（<SERVICE_DIR>/...），所以按整串判
            if _WIN_ABS_RE.fullmatch(tok) or _POSIX_ABS_RE.fullmatch(tok):
                if any(x in tok for x in ("...", "…", "<", ">")):
                    add("path", tok, tok, i, skip="占位符/模板路径，不是具体路径")
                    continue
                if _CFG_EXT_RE.search(tok):
                    cfgm = tok
                    continue                           # 配置文件 → 走 C4
                win = bool(_WIN_ABS_RE.fullmatch(tok))
                if (win and host != "windows") or (not win and host != "posix"):
                    # 跨平台路径：描述的是另一台机器（云主机/容器），本机测了必错。
                    # 记成 skipped 而不是丢掉 —— 让人看见「这条没测，因为跨平台」。
                    add("path", tok, tok, i, expect=not neg,
                        skip=f"跨平台路径（本机是 {_host_flavor()}），可能是另一台机器")
                else:
                    add("path", tok, tok, i, expect=not neg)
                continue

        # C2 命令：只认「`整串是一个命令名` + 声明式措辞」
        for m in _CMD_DECL.finditer(line):
            name = m.group(1)
            if "." in name and not name.lower().endswith((".exe", ".cmd", ".bat", ".ps1")):
                continue                               # `participle` 这类包名不是命令
            add("command", name, name, i, expect=not bool(_RT_NEG.search(line)))

        # C3 端口：只有同一行有「本机/监听/在跑」之类线索才探测
        if i in port_claims and _LOCAL_PORT_CUE.search(line) and not _PORT_NEG.search(line):
            c = port_claims[i]
            add("port", c["value"], c["raw"], i)

        # C4 配置值：同一行的「配置文件 + 键 + 值」三元组
        if cfgm and _SAFE_PATH_RE.match(cfgm):
            for m in re.finditer(r"`([A-Za-z0-9_.\-]{2,40})`\s*(?:=|:|为|是)\s*`?([A-Za-z0-9_.\-]{1,40})`?", line):
                key, val = m.group(1), m.group(2)
                if key.endswith((".yaml", ".yml", ".json", ".toml", ".ini", ".conf", ".cfg")):
                    continue
                add("config", (cfgm, key, val), f"{cfgm}: {key}={val}", i)
    return out


def run_runtime_claim(claim: dict):
    """按 kind 分派到硬编码的探测函数。返回 (ok|None, detail)。"""
    if claim.get("skip"):
        return None, claim["skip"]
    kind, arg = claim["kind"], claim["arg"]
    if kind == "path":
        return probe_path(arg)
    if kind == "command":
        return probe_command(arg)
    if kind == "port":
        return probe_port_listen(arg)
    if kind == "config":
        return probe_config_value(*arg)
    return None, "未知类型"


_KIND_LABEL = {"path": "路径存在", "command": "命令可用", "port": "端口监听", "config": "配置值"}
_KIND_HINT = {
    "path": "先确认是否真的删了：是 → 删该段或改成新路径；不是 → 修路径（本机盘符路径以实测为准）",
    "command": "装回命令，或把「可用 / 在 PATH」的措辞改成现状",
    "port": "服务在跑吗？没起 → 启动后复测；已弃用 → 改正文",
    "config": "读配置文件核对：值变了 → 改正文；配置被改回去了 → 改配置",
}


def _short(s: str, n: int = 60) -> str:
    """表格里保留头尾：纯截断会把 `.../real/tool.txt` 切成 `.../rea`，看着像另一个东西。"""
    s = str(s)
    if len(s) <= n:
        return s
    return s[: n - 26] + " … " + s[-23:]


def cmd_verify(args):
    vault = Path(args.vault).expanduser().resolve()
    out_root = Path(args.out).expanduser().resolve()
    tmp_dir = out_root / DREAM_TMP_NAME
    mem_root = vault / FLAT_DIR
    if not mem_root.is_dir():
        mem_root = vault

    targets = []
    # references/ 也在 vault 根（不是 agent-memory/ 下），单独兜一层；
    # archive/ 与 reports/ 是历史流水，坚决不扫 —— 那里的失效路径是「当时是那样」。
    for sub in (s.strip() for s in args.dirs.split(",") if s.strip()):
        d = mem_root / sub
        if not d.exists():
            d = vault / sub
        if not d.exists():
            continue
        for p in sorted(d.glob("*.md")):
            if args.only and args.only not in p.name:
                continue
            targets.append(p)

    rows = []
    counters = {"passed": 0, "mismatch": 0, "no_listen": 0, "skipped": 0}
    for p in targets:
        rel = p.relative_to(vault).as_posix()
        _fm, body = split_frontmatter(read_text(p))
        claims = extract_runtime_claims(body, p.stem)
        for c in claims:
            ok, detail = run_runtime_claim(c)
            if ok is None:
                status = "skipped"
            elif ok == c["expect"]:
                status = "passed"
            elif c["kind"] == "port" and not ok:
                # 端口没监听 = 可能只是没启动，与「路径被删」不是一回事，单列
                status = "no_listen"
            else:
                status = "mismatch"
            counters[status] += 1
            rows.append({"target": rel, "kind": c["kind"], "text": c["text"],
                         "line": c["line"], "expect": c["expect"],
                         "also": c.get("also") or [],
                         "status": status, "detail": detail})

    for i, r in enumerate(rows, 1):
        r["id"] = f"r{i:03d}"

    host_label = "Windows" if _host_flavor() == "windows" else "POSIX"
    lines = [f"# runtime 实测报告 — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", "",
             f"- vault: `{vault}`",
             f"- 探测主机: **{host_label}（本机）** · 跨平台路径一律跳过",
             f"- 扫描: **{len(targets)} 篇** / 可实测声明 **{len(rows)} 条**",
             f"- 结果: ✅ 通过 **{counters['passed']}** · ❌ 不一致 **{counters['mismatch']}** · "
             f"⚠ 端口未监听 **{counters['no_listen']}** · ⏭ 跳过 **{counters['skipped']}**",
             "",
             "> 有效期是分钟级：端口随时关、路径随时删。本报告**不刷新 `verified`**、"
             "不进 dream 提案、**不能 apply**。",
             "> 不一致只说明「此刻本机不是这样」；若这条事实描述的是另一台机器，本条不适用。", ""]

    mism = [r for r in rows if r["status"] == "mismatch"]
    if mism:
        lines += ["## ❌ 不一致（需人工处理）", ""]
        for r in mism:
            if r["kind"] == "config":
                claim_txt = f"配置值应为 `{r['text'].split('=')[-1]}`"
            else:
                claim_txt = "存在/可用/在跑" if r["expect"] else "不存在/已移除"
            where = f"正文第 {r['line']} 行"
            if r["also"]:
                # 同一路径多处引用：只探测了一次，但每一处都要改，不标出来就会漏改
                where += f"（另有 {len(r['also'])} 处引用：第 " + "、".join(str(x) for x in r["also"]) + " 行）"
            lines += [f"### {r['id']} `{r['target']}` — {_KIND_LABEL[r['kind']]}",
                      "",
                      f"- {where}：`{r['text'][:RUNTIME_EXCERPT]}`",
                      f"- 实测：{r['detail']}",
                      f"- 声称：{claim_txt}",
                      f"- 建议：{_KIND_HINT.get(r['kind'], '人工核对')}",
                      ""]

    def _line_cell(r):
        s = str(r["line"])
        if r["also"]:
            s += f" +{len(r['also'])}"
        return s

    def _detail_cell(r):
        r"""通过项里「声称已删除 + 确实不存在」必须写清楚，否则表格读起来像矛盾：
        `| 路径存在 | D:\...\<DIR>\ | 路径不存在 |` 放在「实测通过」区里，人第一眼会以为判错了。
        """
        if r["status"] == "passed" and not r["expect"]:
            return f"符合「已不存在」：{r['detail']}"
        return r["detail"]

    nolisten = [r for r in rows if r["status"] == "no_listen"]
    if nolisten:
        lines += ["## ⚠ 声称在跑但没有监听（可能只是没启动）", "",
                  "| id | 目标 | 行 | 声明 | 实测 | 建议 |", "|---|---|---|---|---|---|"]
        for r in nolisten:
            lines.append(f"| {r['id']} | `{r['target']}` | {_line_cell(r)} | "
                         f"`{_short(r['text'])}` | {_detail_cell(r)} | "
                         f"服务未启动；起服务后复测，或改正文 |")
        lines.append("")

    skpd = [r for r in rows if r["status"] == "skipped"]
    if skpd:
        lines += ["## ⏭ 跳过（无法判定）", "",
                  "| id | 目标 | 行 | 类型 | 声明 | 原因 |", "|---|---|---|---|---|---|"]
        for r in skpd:
            lines.append(f"| {r['id']} | `{r['target']}` | {_line_cell(r)} | "
                         f"{_KIND_LABEL[r['kind']]} | `{_short(r['text'], 50)}` | {_detail_cell(r)} |")
        lines.append("")

    passed = [r for r in rows if r["status"] == "passed"]
    if passed:
        lines += ["## ✅ 实测通过（不刷新 verified）", "",
                  "> 通过只说明「这一条今天对」，不证明这篇笔记的其他部分对 —— 所以不动 frontmatter。", "",
                  "| id | 目标 | 行 | 类型 | 声明 | 实测 |", "|---|---|---|---|---|---|"]
        for r in passed:
            lines.append(f"| {r['id']} | `{r['target']}` | {_line_cell(r)} | "
                         f"{_KIND_LABEL[r['kind']]} | "
                         f"`{_short(r['text'], 60)}` | {_short(_detail_cell(r), 78)} |")
        lines.append("")

    text_md = "\n".join(lines)
    if args.dry_run:
        print(text_md)
        print(f"\n[dry-run] 未写文件。将写入：{out_root / ('runtime-' + date.today().isoformat() + '.md')}")
        return 0
    target = out_root / f"runtime-{date.today().isoformat()}.md"
    dream_safe_write(target, text_md, tmp_dir)
    print(f"✔ runtime 报告已写入 {target}")
    print(f"  通过 {counters['passed']} · 不一致 {counters['mismatch']} · "
          f"端口未监听 {counters['no_listen']} · 跳过 {counters['skipped']}"
          f"（{len(targets)} 篇 / {len(rows)} 条声明）")
    return 0


# ---------------------------------------------------------------- main

def build_parser():
    p = argparse.ArgumentParser(
        prog="amk",
        description="Agent Memory Kit — 四层本地记忆系统工具",
    )
    p.add_argument("--version", action="version", version=f"amk {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add_vault(sp):
        sp.add_argument("--vault", required=True, help="记忆库根目录")

    sp = sub.add_parser("init", help="初始化四层目录结构")
    add_vault(sp)
    sp.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="L0 字符上限")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("lint", help="体检：frontmatter/标签/死链/空向量/L0 占用")
    add_vault(sp)
    sp.add_argument("--fix", action="store_true", help="安全修复 frontmatter")
    sp.add_argument("--quiet", action="store_true", help="只在有错误时输出")
    sp.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    sp.add_argument("--config", help="Hermes config.yaml 路径（默认按平台探测，用于 auto_prune 检查）")
    sp.add_argument("--layout", choices=["nested", "flat"], default="nested",
                    help="nested：kernel/+memory/（默认）；flat：agent-memory/ 扁平结构")
    sp.add_argument("--l0-path", help="L0 MEMORY.md 路径（flat 模式用，默认 Hermes 配置目录下的 memories/MEMORY.md）")
    sp.add_argument("--user-limit", type=int, default=DEFAULT_USER_LIMIT, help="USER.md 的字符上限（默认 1375）")
    sp.set_defaults(func=cmd_lint)

    sp = sub.add_parser("fmcheck", help="全库 frontmatter 硬错误检查（重复 key / 未闭合 / tags 非法）")
    add_vault(sp)
    sp.set_defaults(func=cmd_fmcheck)

    sp = sub.add_parser("boot", help="生成会话启动上下文包")
    add_vault(sp)
    sp.add_argument("--query", help="附带一个检索关键词")
    sp.add_argument("--max-index", type=int, default=60, help="索引清单最多几条")
    sp.add_argument("--out", help="写入文件而不是打印")
    sp.set_defaults(func=cmd_boot)

    sp = sub.add_parser("promote", help="把过长的 L0 条目下沉到 L1")
    add_vault(sp)
    sp.add_argument("--kernel", help="L0 文件路径（默认 <vault>/kernel/KERNEL.md）")
    sp.add_argument("--target", type=int, default=DEFAULT_TARGET, help="目标占用率%%")
    sp.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--force", action="store_true", help="即使未超阈值也下沉")
    sp.set_defaults(func=cmd_promote)

    sp = sub.add_parser("stats", help="各层统计")
    add_vault(sp)
    sp.add_argument("--layout", choices=["nested", "flat"], default="nested",
                    help="nested：kernel/+memory/（默认）；flat：agent-memory/ 扁平结构")
    sp.add_argument("--l0-path", help="L0 MEMORY.md 路径（flat 模式用）")
    sp.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="MEMORY.md 字符上限（默认 2200）")
    sp.add_argument("--user-limit", type=int, default=DEFAULT_USER_LIMIT, help="USER.md 字符上限（默认 1375）")
    sp.set_defaults(func=cmd_stats)

    sp = sub.add_parser("archive", help="把文件归档到 archive/YYYY-MM/")
    add_vault(sp)
    sp.add_argument("--file", required=True)
    sp.add_argument("--to", help="目标子目录，默认当年当月")
    sp.set_defaults(func=cmd_archive)

    sp = sub.add_parser("gc", help="按文件名日期回收过期流水（只 move 到 archive/，永不删；默认 dry-run）")
    add_vault(sp)
    sp.add_argument("--dirs", default="reports", help="要回收的目录（vault 相对，逗号分隔；默认 reports）")
    sp.add_argument("--days", type=int, default=30, help="文件名日期距今超过这么多天算过期（默认 30）")
    sp.add_argument("--to", help="archive/ 下的目标子目录（默认取 --dirs 第一个，即 reports → archive/reports/）")
    sp.add_argument("--today", help="基准日期 YYYY-MM-DD（默认今天；测试用，不要写死日期）")
    sp.add_argument("--apply", action="store_true", help="真正移动；不加只列清单（dry-run，有过期项退出码 1）")
    sp.set_defaults(func=cmd_gc)

    sp = sub.add_parser("audit-entities", help="实体抽取审计：每篇的实体 → state.db 的 top 会话")
    add_vault(sp)
    sp.add_argument("--output", help="写入 markdown 文件（默认打印到 stdout）")
    sp.add_argument("--state-db", help="state.db 路径（默认与 Hermes config.yaml 同目录）")
    sp.add_argument("--max-age-days", type=int, default=30, help="verified 超过这么多天算过期")
    sp.add_argument("--all", dest="only_expired", action="store_false", help="不按 verified 过滤，扫全部")
    sp.add_argument("--n-threshold", type=int, default=ENTITY_N_THRESHOLD,
                    help=f"命中会话数超过它丢弃（默认 {ENTITY_N_THRESHOLD}）")
    sp.add_argument("--max-entities", type=int, default=25,
                    help="每篇最多保留多少个实体（按区分度排序后截断，默认 25）")
    sp.add_argument("--exclude-recent-hours", type=int, default=24,
                    help="排除最近这么多小时内的会话（默认 24；0 = 不排除）")
    sp.add_argument("--exclude-sources", default="cron,subagent",
                    help="排除这些 source 的会话（默认 cron,subagent —— 自动运行的不算证据来源）")
    sp.set_defaults(func=cmd_audit_entities)

    def add_dream_args(p, with_out=True):
        add_vault(p)
        if with_out:
            p.add_argument("--out", default=DREAM_DEFAULT_OUT, help=f"提案输出根目录（默认 {DREAM_DEFAULT_OUT}）")
        p.add_argument("--state-db", help="state.db 路径（默认与 Hermes config.yaml 同目录）")
        p.add_argument("--l0-path", help="L0 文件路径（默认 memories/MEMORY.md）")

    sp = sub.add_parser("dream", help="离线纠错：实体→证据→提案（只写 dream-output/，不写 L1）")
    add_dream_args(sp)
    sp.add_argument("--lookback", default="0", help="证据只取最近 N 天内的会话（30d / 7d / 0=不限）")
    sp.add_argument("--only", help="只处理文件名含该子串的笔记")
    sp.add_argument("--max-age-days", type=int, default=30, help="verified 超过这么多天算过期")
    sp.add_argument("--all", dest="only_expired", action="store_false", help="不过滤 verified，扫全部")
    sp.add_argument("--exclude-recent-hours", type=int, default=24,
                    help="排除最近这么多小时内的会话（默认 24；0 = 不排除）")
    sp.add_argument("--exclude-sources", default="cron,subagent",
                    help="排除这些 source 的会话（默认 cron,subagent）")
    sp.add_argument("--dry-run", action="store_true", help="只打印提案，不写文件")
    sp.set_defaults(func=cmd_dream)

    sp = sub.add_parser("dream-apply", help="应用提案：默认 dry-run，--yes 才写入（校验 sha256）")
    sp.add_argument("run_dir", help="dream 输出目录（dream-output/<date>-<id>）")
    sp.add_argument("--yes", action="store_true", help="真正写入（不加则只打印 diff）")
    sp.add_argument("--only", help="只应用这些 id（逗号分隔，如 p001,p003）")
    sp.add_argument("--types", help="只应用这些类型（逗号分隔，如 edit,create 或 contradicted,stale）")
    sp.add_argument("--min-confidence", choices=["low", "medium", "high"],
                    help="只应用置信度不低于该值的条目")
    sp.add_argument("--no-stamp", dest="stamp", action="store_false",
                    help="不写 updated/updated_by/model（默认写）")
    sp.set_defaults(func=cmd_dream_apply)

    sp = sub.add_parser("dream-restore", help="撤销一次 dream-apply：按备份还原被覆盖文件 / 删除新建文件（默认 dry-run）")
    sp.add_argument("run_dir", help="那次 apply 的 run 目录")
    sp.add_argument("--yes", action="store_true", help="真正还原（不加则只打印）")
    sp.add_argument("--force", action="store_true", help="apply 之后又被改过的文件也强行还原")
    sp.set_defaults(func=cmd_dream_restore)

    sp = sub.add_parser("dream-status", help="列出提案状态与 .dream-lock 情况")
    add_vault(sp)
    sp.add_argument("--out", default=DREAM_DEFAULT_OUT, help="提案输出根目录")
    sp.set_defaults(func=cmd_dream_status)

    sp = sub.add_parser("verify", help="C 方案：实测本机状态（路径/命令/端口/配置）→ runtime-<date>.md")
    add_vault(sp)
    sp.add_argument("--out", default=DREAM_DEFAULT_OUT, help=f"报告输出根目录（默认 {DREAM_DEFAULT_OUT}）")
    sp.add_argument("--dirs", default="facts,procedures,references",
                    help="要扫的子目录，逗号分隔（默认 facts,procedures,references；"
                         "references 在 vault 根，自动兜底查找）")
    sp.add_argument("--only", help="只处理文件名含该子串的笔记")
    sp.add_argument("--dry-run", action="store_true", help="只打印报告，不写文件")
    sp.set_defaults(func=cmd_verify)

    sp = sub.add_parser("dream-semantic",
                        help="语义层 dreaming：断链补缺口 + 目录 wiki 索引（LLM 判断，只写 dream-output/）")
    add_vault(sp)
    sp.add_argument("--out", default=DREAM_DEFAULT_OUT, help=f"提案输出根目录（默认 {DREAM_DEFAULT_OUT}）")
    sp.add_argument("--task", choices=["gap", "wiki", "both"], default="gap",
                    help="gap=断链补缺口；wiki=目录索引页；both=两件都做（默认 gap）")
    sp.add_argument("--model", default="qwen-flash", help="网关模型名（默认 qwen-flash：响应快、JSON 稳定）")
    sp.add_argument("--api-base", help="网关 base_url（默认读 config.yaml / FREELMAPI_BASE_URL）")
    sp.add_argument("--skip", default="", help="额外跳过的顶层目录，逗号分隔")
    sp.add_argument("--min-hits", type=int, default=1, help="断链至少被引用几次才处理（默认 1）")
    sp.add_argument("--max-targets", type=int, default=40, help="本次最多处理多少个断链目标（默认 40）")
    sp.add_argument("--top-k", type=int, default=8, help="每个断链给 LLM 几个候选（默认 8）")
    sp.add_argument("--min-conf", type=float, default=SEM_MIN_CONF,
                    help=f"改链所需最低置信度（默认 {SEM_MIN_CONF}）")
    sp.add_argument("--allow-create", action="store_true", help="允许提案新建缺失页（默认只改链/keep）")
    sp.add_argument("--min-create-hits", type=int, default=3, help="新建页要求的最少引用次数（默认 3）")
    sp.add_argument("--create-dir", default="wiki/concepts", help="新建页放哪个目录（默认 wiki/concepts）")
    sp.add_argument("--llm-page", action="store_true",
                    help="新页由模型整篇生成（默认只做「提取式落点页」：正文全用库内原文摘录，无幻觉）")
    sp.add_argument("--wiki-dirs", default="wiki/concepts", help="要生成索引页的目录，逗号分隔")
    sp.add_argument("--min-wiki-files", type=int, default=5, help="目录少于这么多篇就不生成索引（默认 5）")
    sp.add_argument("--max-wiki-files", type=int, default=60, help="索引最多归纳多少篇（默认 60）")
    sp.add_argument("--max-calls", type=int, default=120, help="LLM 调用硬预算（默认 120）")
    sp.add_argument("--timeout", type=int, default=90, help="单次调用超时秒数（默认 90）")
    sp.add_argument("--dry-run", action="store_true", help="只打印提案，不写文件")
    sp.set_defaults(func=cmd_dream_semantic)

    sp = sub.add_parser("dream-conflicts",
                        help="语义矛盾检测：同主语不同值 → LLM 判 conflict/same/distinct（只写 dream-output/）")
    add_vault(sp)
    sp.add_argument("--out", default=DREAM_DEFAULT_OUT, help=f"提案输出根目录（默认 {DREAM_DEFAULT_OUT}）")
    sp.add_argument("--model", default="qwen-flash", help="网关模型名（默认 qwen-flash）")
    sp.add_argument("--api-base", help="网关 base_url（默认读 config.yaml / FREELMAPI_BASE_URL）")
    sp.add_argument("--dirs", default="agent-memory/facts,agent-memory/procedures",
                    help="要扫的目录（vault 相对，逗号分隔；默认 agent-memory/facts,agent-memory/procedures）")
    sp.add_argument("--max-pairs", type=int, default=25, help="本次最多判多少对候选（默认 25）")
    sp.add_argument("--timeout", type=int, default=90, help="单次调用超时秒数（默认 90）")
    sp.add_argument("--dry-run", action="store_true", help="只打印提案，不写文件")
    sp.set_defaults(func=cmd_dream_conflicts)

    sp = sub.add_parser("refresh-index",
                        help="现算统计数字并刷新 README/index 的 AUTO 块（默认只检查，过期退出码 1）")
    add_vault(sp)
    sp.add_argument("--files", default="",
                    help="要处理的文件，逗号分隔（默认 README.md,index.md,reports/README.md）")
    sp.add_argument("--write", action="store_true", help="真正写回；不加则只检查")
    sp.set_defaults(func=cmd_refresh_index)

    sp = sub.add_parser("stamp",
                        help="把 updated / updated_by / model 写进 frontmatter（替换式，绝不追加）")
    add_vault(sp)
    sp.add_argument("--files", required=True, help="文件或目录，逗号分隔（相对 vault）")
    sp.add_argument("--by", default=STAMP_DEFAULT_BY,
                    help="写入者：agent / cron / dream-semantic / verify / 人工")
    sp.add_argument("--model", default=None, help="使用的模型（不传则不动 model 字段）")
    sp.add_argument("--date", default=None, help="日期，默认今天")
    sp.add_argument("--dry-run", action="store_true", help="只打印，不写")
    sp.set_defaults(func=cmd_stamp)

    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
