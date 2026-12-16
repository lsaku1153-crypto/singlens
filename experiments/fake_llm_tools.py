"""按脚本返回 tool_calls 的假模型 —— 用来离线验证循环本身。

为什么不复用 `fake_llm_server.py`：那个是按 `--mode` 返回固定文本，验的是
`coach.generate()` 的三条分支；这里要验的是"多轮工具调用 + 预算 + 重写"，
需要**按顺序**返回不同响应。

脚本格式（JSON）：

    {"turns": [
      {"tool_calls": [{"name": "get_report_overview", "arguments": {}}]},
      {"tool_calls": [{"name": "get_phrase", "arguments": {"line_no": 2}}]},
      {"content": "……"}
    ]}

每收到一个请求消费一轮；轮次用完后重复最后一轮。
脚本文件按 mtime 热重载：评测脚本每个用例重写一次，就能复用同一个进程。

    .venv\\Scripts\\python.exe experiments/fake_llm_tools.py --script x.json --port 8040
"""
from __future__ import annotations

import argparse
import json
import os
import time
from http.server import BaseHTTPRequestHandler, HTTPServer


class H(BaseHTTPRequestHandler):
    script: dict = {"turns": [{"content": "空脚本"}]}
    script_path = ""
    mtime = 0.0
    idx = 0
    seen: list = []
    delay = 0.0            # 每块 SSE 之间睡多久（流式 UI 验收用）

    def log_message(self, *a):  # 静音
        pass

    def _reload(self) -> None:
        """脚本变了就重载并归零。"""
        try:
            m = os.path.getmtime(H.script_path)
        except OSError:
            return
        if m != H.mtime:
            with open(H.script_path, encoding="utf-8") as f:
                H.script = json.load(f)
            H.mtime = m
            H.idx = 0

    def _sse(self, payload: dict) -> None:
        line = "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"
        self.wfile.write(line.encode("utf-8"))
        self.wfile.flush()
        if H.delay:
            time.sleep(H.delay)

    def _stream(self, body: dict, turn: dict) -> None:
        """按 OpenAI 兼容格式吐 SSE：content 分块 / tool_calls 按 index 累积。"""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        if turn.get("tool_calls"):
            for i, tc in enumerate(turn["tool_calls"]):
                self._sse({"choices": [{"delta": {"tool_calls": [{
                    "index": i, "id": f"call_{H.idx}_{i}", "type": "function",
                    "function": {"name": tc["name"],
                                 "arguments": json.dumps(tc.get("arguments") or {},
                                                         ensure_ascii=False)},
                }]}}]})
            self._sse({"choices": [{"delta": {}, "finish_reason": "tool_calls"}]})
        else:
            text = str(turn.get("content") or "")
            for start in range(0, len(text), 12):
                self._sse({"choices": [{"delta": {"content": text[start:start + 12]}}]})
            self._sse({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        if (body.get("stream_options") or {}).get("include_usage"):
            self._sse({"choices": [], "usage": {
                "prompt_tokens": 100, "completion_tokens": 20,
                "prompt_cache_hit_tokens": 60}})
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()
        self.close_connection = True

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except ValueError:
            body = {}
        self._reload()
        H.seen.append({
            "messages": len(body.get("messages") or []),
            "tools": len(body.get("tools") or []),
            "tool_choice": body.get("tool_choice"),
            "thinking": (body.get("thinking") or {}).get("type"),
            "stream": bool(body.get("stream")),
        })

        turns = H.script.get("turns") or [{"content": ""}]
        turn = turns[min(H.idx, len(turns) - 1)]
        H.idx += 1

        if body.get("stream"):
            self._stream(body, turn)
            return

        msg: dict = {"role": "assistant", "content": turn.get("content") or ""}
        if turn.get("tool_calls"):
            msg["tool_calls"] = [{
                "id": f"call_{H.idx}_{i}",
                "type": "function",
                "function": {"name": tc["name"],
                             "arguments": json.dumps(tc.get("arguments") or {},
                                                     ensure_ascii=False)},
            } for i, tc in enumerate(turn["tool_calls"])]

        out = {"choices": [{"message": msg}],
               "usage": {"prompt_tokens": 100, "completion_tokens": 20}}
        raw = json.dumps(out, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", required=True)
    ap.add_argument("--port", type=int, default=8040)
    ap.add_argument("--delay-ms", type=int, default=0,
                    help="每块 SSE 之间睡多久（默认 0；流式 UI 验收用）")
    a = ap.parse_args()
    H.delay = max(0, a.delay_ms) / 1000.0
    H.script_path = a.script
    with open(a.script, encoding="utf-8") as f:
        H.script = json.load(f)
    H.mtime = os.path.getmtime(a.script)
    print(f"fake-llm-tools on {a.port}  {a.script}")
    HTTPServer(("127.0.0.1", a.port), H).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
