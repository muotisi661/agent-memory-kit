# 10 · Dead Ends：给压缩摘要加上"负知识"

> 上下文压缩既要保住"做过什么"，也要保住"什么没做成"。
> 本文讲后者：从被压缩的区段里机械提取**已失败的工具调用**，作为死路账本注入摘要，
> 避免智能体在六轮之后重新踩同一个坑。

---

## 问题

长会话触发压缩后，摘要通常保留了任务进展、决策和待办 —— 但**失败尝试会被摘要抹平**。

后果是可预测的：

1. 智能体在第 20 轮试过 `pip install X`，失败；
2. 压缩发生，失败记录被摘要成一句"安装依赖时遇到问题"或直接消失；
3. 第 30 轮又需要依赖 X，于是**原样重试**，再失败一次。

每次重试都消耗轮次、token 和用户的耐心。某类失败（网络、权限、版本不兼容）
重试十次结果也完全一样 —— 这类失败本身就是信息，需要被记住。

## 是什么

**死路账本（Dead Ends）** 是摘要中的一个固定段落，列出被压缩区段里
**已经证明不可行的操作路径**，并显式标注"不要原样重试"：

```
## Dead Ends (already failed — do not retry unchanged)
- `terminal` `pip install hindsight-all 2>&1 | tail -5` → timed out
- `terminal` `pip install hindsight` → exit code 1
- `terminal` `python -c "import hindsight..."` → Traceback · ModuleNotFoundError
```

阅读者拿到摘要后知道两件事：任务到哪了（正向），以及哪些路走不通（负向）。

## 四条设计原则

### 1. 机械化提取，不用 LLM

死路账本与锚点索引（Anchor Index）同源：**正则扫描 + 结构化判定**，
零 LLM 调用。理由是：

- 失败信号是格式化的（`exit code 1`、`Traceback`、`timed out`），正则足够；
- LLM 参与摘要会改写原文，而"哪些命令失败了"必须逐字保留；
- 每次压缩都调一次 LLM 提取负知识，成本不划算。

### 2. 只读工具不算死路

这是**误报的根源**。`read_file`、`web_search`、`search_files` 这类观察型工具，
输出里本来就包含错误字符串 —— 读一份源码，源码里写着 `except Exception as exc:`，
不能因此判定"读文件失败了"。

解法：维护一份**只读工具白名单**，白名单里的工具调用一律不参与死路判定。
写入型 / 执行型工具（terminal、execute_code、patch 等）才是死路的来源。

第一版没有白名单时，一次压缩能刷出十条假墓碑，全部来自被读取的源码正文。

### 3. 正则必须行首锚定

判定 `ModuleNotFoundError: xxx` 这类错误串时，正则前面加行首锚定 `(?m)^\s*`：

```python
re.compile(r"(?m)^\s*(?:[A-Za-z_]{0,40}(?:Error|Exception))\s*:")
```

只认真正位于行首的错误行，不认代码正文里缩进引用的错误类型名。
不锚定的话，任何贴了错误处理代码的会话都会被误判。

### 4. 条数与字符双上限，幂等追加

- 最多 20 条、最多 4000 字符 —— 死路账本自身不能成为新的上下文负担；
- 写入时判断 `if heading not in summary`，二次增强不重复追加；
- 同一命令重复失败合并计数（`(2x)`），不占多条名额。

## 实现骨架

以 Python 伪代码示意，适配任意压缩实现：

```python
DEAD_END_PATTERNS = [
    ("exit",      re.compile(r"(?:[Ee]xit code|exit_code)[:\s]*([1-9]\d{0,2})")),
    ("traceback", re.compile(r"(?m)^Traceback \(most recent call last\)")),
    ("timeout",   re.compile(r"(?i)\b(?:timed? ?out|timeout)\b")),
    ("error",     re.compile(r"(?m)^\s*[A-Za-z_]{0,40}(?:Error|Exception)\s*:")),
]

OBSERVER_TOOLS = {"read_file", "search_files", "web_search", "web_extract",
                  "skill_view", "vision_analyze"}   # 按自己的工具集调整

def build_dead_ends(messages, max_items=20, max_chars=4000):
    seen, items = {}, []
    for msg in messages:
        for call in extract_tool_calls(msg):          # 抽工具名 + 命令 + 输出
            if call.tool in OBSERVER_TOOLS:
                continue
            for kind, pat in DEAD_END_PATTERNS:
                m = pat.search(call.output or "")
                if m:
                    sig = signature(call)              # 命令归一化，用于去重
                    if sig in seen:
                        seen[sig] += 1
                    else:
                        seen[sig] = 1
                        items.append(f"- `{call.tool}` `{call.cmd}` → {kind}")
                    break
    out = []
    for line in items[:max_items]:
        sig = line
        out.append(f"{line} ({seen[sig]}x)" if ... else line)
    text = "\n".join(out)
    return text[:max_chars]
```

挂载方式（以 Hermes 的 `ContextCompressor` 为例，适配层实现见
[`examples/patches/hermes-dead-ends.patch`](../examples/patches/hermes-dead-ends.patch)）：

```python
sections = (
    (_LEAN_DEAD_ENDS_HEADING, _build_dead_ends),   # 新增：排在最前
    (_LEAN_ANCHOR_HEADING,    _build_anchor_index),
    # ... 原有段落
)
```

## 验收清单

上线前跑这六项，前五项必须全绿：

| 项 | 检查 | 通过标准 |
|----|------|---------|
| 1 | 配置开关 | 压缩启用、引擎指向正确实现 |
| 2 | 代码在位 | 常量 / 函数 / 挂载点 / 白名单四处齐全 |
| 3 | 正例 | 真实失败调用（如 exit code 1）被抓到并记录命令 |
| 4 | 反例 | 只读工具输出里的错误字符串**不**产生墓碑 |
| 5 | 幂等 | 二次增强后长度不变、段落不重复 |
| 6 | 抽样 | 真实会话随机抽 6 个，误报数为 0 |

**判定口径**：真正要看的不是"有没有墓碑"，而是**误报是否为 0**。
有墓碑和空墓碑都属正常 —— 大量误报比没有功能更糟，会让阅读者忽略整段。

## 与其他机制的边界

| 机制 | 保留什么 | 丢失什么 |
|------|---------|---------|
| 原文归档 | 全部 | 不丢，但默认不被阅读 |
| 锚点索引（Anchor Index） | 精确标识符：PR 号、SHA、路径、URL | 不判定成败 |
| 摘要正文 | 任务进展、决策、待办 | 失败尝试被抹平 |
| **死路账本（Dead Ends）** | **已证明失败的路径** | — |

四者互补：原文可回查（L3 归档 + 全文检索），锚点防改写，摘要保进展，
死路账本防重试。

## 适用范围

- 长周期、多轮次、工具调用密集的智能体会话；
- 频繁运行同一条命令试错的场景（装依赖、调网络、改配置）；
- 不适合短会话和纯问答型使用 —— 没有压缩就没有承载段落。

---

*本章源自一次真实补丁开发：190 行 diff、6 项验收、6 个会话抽样误报 0。
补丁与验收脚本形态见 `examples/patches/`。*
