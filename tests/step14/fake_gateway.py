#!/usr/bin/env python3
"""step14 的离线假网关：对 dream-conflicts 的判断题给出可预测的回答，绝不联网。"""
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 18098


def handle(system: str, user: str) -> dict:
    if "是否互相矛盾" not in system:
        return {"relation": "distinct", "newer": "unknown", "reason": "不是冲突任务"}
    if "MySQL" in user and "PostgreSQL" in user:
        return {"relation": "conflict", "newer": "b",
                "reason": "同主语两个数据库值，日期更晚的是 PostgreSQL"}
    if "Docker Compose" in user:
        return {"relation": "same", "newer": "unknown", "reason": "同一部署方式的两种写法"}
    return {"relation": "distinct", "newer": "unknown", "reason": "同名不同实体"}


class H(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n).decode("utf-8"))
        msgs = body.get("messages") or []
        system = "".join(m.get("content", "") for m in msgs if m.get("role") == "system")
        user = "".join(m.get("content", "") for m in msgs if m.get("role") == "user")
        try:
            out = handle(system, user)
        except Exception as e:  # 让测试看得见
            out = {"error": str(e)}
        payload = {"id": "fake-14", "object": "chat.completion", "model": body.get("model"),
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
