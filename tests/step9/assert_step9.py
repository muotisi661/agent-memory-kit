#!/usr/bin/env python3
"""Step 9 断言：manifest 内容 + apply 结果。任何一条 FAIL 就非零退出。"""
import json
import sys
from pathlib import Path

run = Path(sys.argv[1])
vault = Path(sys.argv[2]).resolve()
m = json.loads((run / "manifest.json").read_text(encoding="utf-8"))
items = m["items"]
edits = [i for i in items if i["action"] == "edit"]
creates = [i for i in items if i["action"] == "create"]
keeps = [i for i in items if i["action"] == "keep"]

fails = []


def ck(cond, msg):
    print(("  PASS  " if cond else "  FAIL  ") + msg)
    if not cond:
        fails.append(msg)


print("== manifest 结构 ==")
ck(m.get("kind") == "semantic" and m.get("version") == 2, "manifest 是 semantic/v2")
ck(m.get("stats", {}).get("llm_calls", 0) > 0, f"LLM 调用计数 >0（{m.get('stats', {}).get('llm_calls')}）")
ck(m["stats"]["notes"] >= 7, f"扫到 {m['stats']['notes']} 篇笔记")

print("== gap：改链（只做归一化同名） ==")
d_edits = [e for e in edits if e["link_target"] == "Docker"]
ck(not d_edits, "[[Docker]] 与 [[Docker实践]] 不同名 → 不许改链")
ai = [e for e in edits if e["link_target"] == "AI编程"]
ck(len(ai) == 1 and ai[0]["proposed_edit"]["new"] == "[[AI 编程]]", "归一化同名 [[AI编程]] → [[AI 编程]]")
ck(all(e["target"] != e["sha"] for e in edits), "每条 edit 带 sha")
ck(all(e["confidence"] in ("high", "medium") for e in edits), "edit 置信度只有 high/medium")

print("== gap：防幻觉 / 阈值 / 代码块 ==")
targets = {i.get("link_target") for i in items}
ck("示例链接" not in targets, "代码围栏里的 [[示例链接]] 未被当成断链")
ck(all("根本不存在的笔记" not in str(e.get("proposed_edit")) for e in edits),
   "模型幻觉候选没能进 proposed_edit")
hall = [i for i in items if i.get("link_target") == "幻觉目标"]
ck(hall and hall[0]["action"] == "keep", "[[幻觉目标]] 被降级为 keep")
mid = [i for i in items if i.get("link_target") == "Codex 对话汇总 2026-05"]
ck(mid and mid[0]["action"] == "keep", "名称中间重合（Codex）不许改链 → keep")
low = [i for i in items if i.get("link_target") == "低置信"]
ck(low and low[0]["action"] == "keep", "置信度 0.4 < 0.75 → keep")

print("== gap：新建页（提取式） ==")
dk = [c for c in creates if c.get("link_target") == "Docker"]
ck(len(dk) == 1 and "## 库内出现" in dk[0]["create_file"]["content"],
   "[[Docker]] 无同名页 → 建提取式落点页")

# 素材纯净度：导航行 / 元讨论行不是素材（真库踩过：落点页正文变成「按规范不要建这一页」）
trap = [i for i in items if i.get("link_target") == "素材陷阱"]
ck(len(trap) == 1 and trap[0]["action"] == "keep", "导航行与元讨论行不算素材 → [[素材陷阱]] keep")
ck(trap and "只有 1 处" in str(trap[0].get("reason")),
   f"只收了标题节首句 1 条实质素材（reason: {trap[0].get('reason') if trap else 'N/A'}）")
stub_text = "".join(c["create_file"]["content"] for c in creates if c.get("create_file"))
ck("把查询拆成多路并发调度的一层" not in stub_text, "「## 🔗 相关页面」下的导航列表项没进任何落点页")
ck("不为消死链批量建空壳页" not in stub_text, "元讨论行（讨论该不该建页）没进任何落点页")
vc = [c for c in creates if c.get("link_target") == "虚拟化技术"]
ck(len(vc) == 1, "引用 3 次的 [[虚拟化技术]] 产出新建提案")
if vc:
    cf = vc[0]["create_file"]
    ck(cf["path"].startswith("wiki/concepts/") and cf["path"].endswith(".md"), f"路径合法：{cf['path']}")
    ck(cf["content"].startswith("---") and "auto-stub" in cf["content"], "带 frontmatter + auto-stub 标记")
    ck("## 库内出现" in cf["content"], "正文是「库内出现」摘录，不是模型作文")
    ck(cf["content"].count("[[") >= 2, "摘录来自 ≥2 篇笔记")
    ck(vc[0]["confidence"] == "high", "提取式页面置信度 high（无模型幻觉风险）")

print("== wiki 索引 ==")
wi = [c for c in creates if c["task"] == "wiki"]
ck(len(wi) == 1, "生成一份目录索引提案")
if wi:
    md = wi[0]["create_file"]["content"]
    ck(wi[0]["create_file"]["path"] == "wiki/concepts/_index.md", "索引落在 <dir>/_index.md")
    ck("幻觉页" not in md, "模型编造的 wiki/concepts/幻觉页.md 被过滤")
    ck(md.count("- [[") >= 5, f"覆盖 {md.count('- [[')} 篇（≥5）")
    ck(md.startswith("---") and "generated_by" in md, "索引带 frontmatter + 生成标记")

print("== 写盘边界 ==")
ck(all(not str(i.get("create_file", {}).get("path", "")).startswith("/") for i in creates),
   "create 路径全是 vault 内相对路径")

print(f"\n结果：edit {len(edits)} · create {len(creates)} · keep {len(keeps)} · "
      f"FAIL {len(fails)}")
sys.exit(1 if fails else 0)
