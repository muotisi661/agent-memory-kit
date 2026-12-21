#!/usr/bin/env python3
"""step9 的离线假网关：按请求内容返回可预测的 JSON，绝不联网。

用途：让 dream-semantic 的端到端验收可重复，不依赖 FreeLLMAPI 额度与网络。
它同时扮演「会幻觉的模型」：对 [[幻觉目标]] 故意返回一个不存在的候选名，
用来验证 sem_resolve_choice 的防幻觉拦得住。
"""
import json
import re
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 18099


def page_content(title: str) -> str:
    return (
        "---\n"
        "tags:\n"
        "  - concept\n"
        f"date: 2026-12-08\n"
        "---\n\n"
        f"# {title}\n\n"
        f"{title} 是把物理资源抽象成可分配单元的一层机制。库内多处笔记在讲容器与隔离时"
        f"都会提到它，但没有单独成页。本文只按库内已有摘录归纳：它解决的是「同一台机器上"
        f"多份环境互不干扰」的问题，代价是多一层调度开销。\n\n"
        "## 它解决什么\n\n"
        "把环境差异从应用里挪出去：依赖、权限、网络命名空间都由这一层提供，"
        "应用只看见自己的那一份。这样同一份产物在开发机和服务器上跑起来行为一致。\n\n"
        "## 与相邻概念的区别\n\n"
        "与进程隔离相比，它多了一层资源配额；与完整虚拟机相比，它共享内核、启动更快。"
        "选择时看的是「隔离强度」与「启动开销」这两端的取舍，而不是哪个更先进。\n\n"
        "## 库内相关笔记\n\n"
        "- [[沙箱]]：从安全隔离角度看同一件事\n"
        "- [[Docker实践]]：具体到命令与镜像\n"
    )


def handle(system: str, user: str) -> dict:
    # 1) 生成概念页
    if "补一个缺失的概念页" in system:
        m = re.search(r"缺失页标题：(\S+)", user)
        title = m.group(1) if m else "未命名"
        if "短页" in title:
            return {"content": "# 太短\n\n只有这一行。"}
        if "空洞" in title:
            return {"content": "---\ntags:\n  - concept\ndate: 2026-12-08\n---\n\n# 空洞\n\n待补充。"}
        return {"content": page_content(title)}
    # 2) 目录索引
    if "索引页（wiki 表示）" in system:
        paths = re.findall(r"^- ([\w\-./\u4e00-\u9fff]+\.md) ::", user, re.M)
        return {
            "intro": "本目录是概念层的百科页，按主题分组。",
            "groups": [
                {"name": "隔离与运行时",
                 "items": [{"path": p, "desc": "相关概念"} for p in paths[:3]]},
                {"name": "其余",
                 "items": [{"path": p, "desc": "补充概念"} for p in paths[3:]]
                 + [{"path": "wiki/concepts/幻觉页.md", "desc": "这条不该出现"}]},
            ],
        }
    # 3) 断链判断
    m = re.search(r"断链：\[\[([^\]]+)\]\]", user)
    tgt = m.group(1) if m else ""
    if tgt == "Docker":
        # 候选 Docker实践 不同名 → 不允许改链，模型在这里提出 create 落点页
        return {"action": "create", "target": "", "confidence": 0.9, "reason": "无同名页"}
    if tgt == "AI编程":
        return {"action": "link", "target": "wiki/concepts/AI 编程", "confidence": 0.9,
                "reason": "归一化同名"}
    if tgt == "幻觉目标":
        return {"action": "link", "target": "根本不存在的笔记", "confidence": 0.99,
                "reason": "故意幻觉"}
    if tgt == "Codex 对话汇总 2026-05":
        return {"action": "link", "target": "1", "confidence": 0.95,
                "reason": "都含 Codex（故意中间重合）"}
    if tgt == "低置信":
        return {"action": "link", "target": "1", "confidence": 0.4, "reason": "不确定"}
    if tgt == "虚拟化技术":
        return {"action": "create", "target": "", "confidence": 0.8, "reason": "通用概念无页"}
    if tgt == "短页概念":
        return {"action": "create", "target": "", "confidence": 0.8, "reason": "试生成短页"}
    if tgt == "素材陷阱":
        return {"action": "create", "target": "", "confidence": 0.8, "reason": "通用概念无页"}
    return {"action": "keep", "target": "", "confidence": 0.5, "reason": "概念占位"}


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n).decode("utf-8"))
        # 记录收到的每个请求，供「发模型前脱敏」断言用
        try:
            with open("fake_gateway_requests.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps(body, ensure_ascii=False) + "\n")
        except OSError:
            pass
        msgs = body.get("messages") or []
        system = "".join(m.get("content", "") for m in msgs if m.get("role") == "system")
        user = "".join(m.get("content", "") for m in msgs if m.get("role") == "user")
        try:
            out = handle(system, user)
        except Exception as e:  # 让测试看得见
            out = {"error": str(e)}
        payload = {"id": "fake-1", "object": "chat.completion", "model": body.get("model"),
                   "choices": [{"index": 0, "finish_reason": "stop",
                                "message": {"role": "assistant",
                                            "content": json.dumps(out, ensure_ascii=False)}}],
                   "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print(f"fake gateway on http://127.0.0.1:{PORT}/v1", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
