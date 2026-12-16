"""客户端：连接复用、流式解析、重试边界。

用一个本地 HTTP server 而不是 monkeypatch `urlopen`：
连接复用必须真的复用同一条 TCP 连接，mock 掉就没法验。
"""
from __future__ import annotations

import http.server
import json
import threading
import urllib.error

import pytest

from analysis.agent import client


@pytest.fixture
def llm_server():
    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        connections = 0
        requests: list[dict] = []
        mode = "json"          # json | stream_text | stream_tools | json_plain

        def setup(self):
            super().setup()
            type(self).connections += 1

        def log_message(self, *a):  # 静音
            pass

        def _read(self):
            n = int(self.headers.get("Content-Length") or 0)
            try:
                return json.loads(self.rfile.read(n) or b"{}")
            except ValueError:
                return {}

        def _sse(self, obj):
            self.wfile.write(("data: " + json.dumps(obj, ensure_ascii=False)
                              + "\n\n").encode("utf-8"))
            self.wfile.flush()

        def _json(self):
            raw = json.dumps({"choices": [{"message": {
                "role": "assistant", "content": "ok"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self):  # noqa: N802
            body = self._read()
            type(self).requests.append(body)
            if body.get("stream") and type(self).mode != "json_plain":
                keep = type(self).mode == "stream_keepalive"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                if keep:
                    self.send_header("Transfer-Encoding", "chunked")
                else:
                    self.send_header("Connection", "close")
                self.end_headers()

                def emit(obj):
                    raw = ("data: " + json.dumps(obj, ensure_ascii=False)
                           + "\n\n").encode("utf-8")
                    if keep:
                        self.wfile.write(f"{len(raw):X}\r\n".encode() + raw + b"\r\n")
                    else:
                        self.wfile.write(raw)
                    self.wfile.flush()

                def finish():
                    raw = b"data: [DONE]\n\n"
                    if keep:
                        self.wfile.write(f"{len(raw):X}\r\n".encode() + raw + b"\r\n")
                        self.wfile.write(b"0\r\n\r\n")
                    else:
                        self.wfile.write(raw)
                    self.wfile.flush()

                if type(self).mode == "stream_tools":
                    emit({"choices": [{"delta": {"tool_calls": [{
                        "index": 0, "id": "c1", "type": "function",
                        "function": {"name": "get_phrase",
                                     "arguments": '{"line_no":'}}]}}]})
                    emit({"choices": [{"delta": {"tool_calls": [{
                        "index": 0, "function": {"arguments": "2}"}}]}}]})
                    emit({"choices": [{"delta": {},
                                       "finish_reason": "tool_calls"}]})
                else:
                    for part in ("你好，", "这是", "流式回答。"):
                        emit({"choices": [{"delta": {"content": part}}]})
                    emit({"choices": [{"delta": {}, "finish_reason": "stop"}]})
                emit({"choices": [], "usage": {
                    "prompt_tokens": 11, "completion_tokens": 7,
                    "prompt_cache_hit_tokens": 3}})
                finish()
                # keep=True 时不设 close_connection：模拟真实 API 的 keep-alive SSE。
                if not keep:
                    self.close_connection = True
                return
            self._json()

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield H, f"http://127.0.0.1:{server.server_address[1]}"
    client.reset_pool()
    server.shutdown()
    server.server_close()
    thread.join(timeout=3)


@pytest.fixture(autouse=True)
def _env(llm_server, monkeypatch):
    _h, base = llm_server
    monkeypatch.setenv("SINGLENS_LLM_BASE", base)
    monkeypatch.setenv("SINGLENS_LLM_MODEL", "fake-model")
    monkeypatch.delenv("SINGLENS_LLM_THINKING", raising=False)


def test_keep_alive_reuses_connection(llm_server):
    H, _base = llm_server
    a = client.chat([{"role": "user", "content": "hi"}], key="k")
    b = client.chat([{"role": "user", "content": "again"}], key="k")
    assert a["choices"][0]["message"]["content"] == "ok"
    assert b["choices"][0]["message"]["content"] == "ok"
    assert H.connections == 1, "两次调用应该复用同一条连接"


def test_stream_text_deltas(llm_server):
    H, _base = llm_server
    H.mode = "stream_text"
    parts: list[str] = []
    out = client.chat_stream([{"role": "user", "content": "hi"}], key="k",
                             on_delta=parts.append)
    text = "".join(parts)
    assert text == "你好，这是流式回答。"
    assert out["choices"][0]["message"]["content"] == text
    assert out["usage"]["prompt_cache_hit_tokens"] == 3
    sent = H.requests[-1]
    assert sent.get("stream") is True
    assert sent.get("stream_options") == {"include_usage": True}


def test_stream_accumulates_tool_calls(llm_server):
    H, _base = llm_server
    H.mode = "stream_tools"
    out = client.chat_stream([{"role": "user", "content": "hi"}], key="k")
    calls = out["choices"][0]["message"]["tool_calls"]
    assert calls[0]["id"] == "c1"
    assert calls[0]["function"]["name"] == "get_phrase"
    assert json.loads(calls[0]["function"]["arguments"]) == {"line_no": 2}


def test_stream_keepalive_reuses_connection(llm_server):
    """流式读完 [DONE] 后要把终止块读掉，否则复用会 CannotSendRequest。"""
    H, _base = llm_server
    H.mode = "stream_keepalive"
    a = client.chat_stream([{"role": "user", "content": "hi"}], key="k")
    b = client.chat_stream([{"role": "user", "content": "again"}], key="k")
    assert a["choices"][0]["message"]["content"] == "你好，这是流式回答。"
    assert b["choices"][0]["message"]["content"] == "你好，这是流式回答。"
    assert H.connections == 1, "两次流式调用应该复用同一条 keep-alive 连接"


def test_gateway_ignoring_stream_falls_back_to_json(llm_server):
    """网关无视 stream=true、直接回 JSON 时，不能把内容丢掉。"""
    H, _base = llm_server
    H.mode = "json_plain"
    out = client.chat_stream([{"role": "user", "content": "hi"}], key="k")
    assert out["choices"][0]["message"]["content"] == "ok"


def test_retry_once_on_network_error(monkeypatch):
    calls = {"n": 0}

    def fake(base, key, body, timeout):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("connection reset")
        return {"choices": [{"message": {"content": "ok"}}]}

    monkeypatch.setattr(client, "_post_json", fake)
    out = client.chat([{"role": "user", "content": "hi"}], key="k", retries=1)
    assert out["choices"][0]["message"]["content"] == "ok"
    assert calls["n"] == 2


def test_no_retry_on_auth_error(monkeypatch):
    calls = {"n": 0}

    def fake(base, key, body, timeout):
        calls["n"] += 1
        raise urllib.error.HTTPError("u", 401, "unauthorized", {}, None)

    monkeypatch.setattr(client, "_post_json", fake)
    with pytest.raises(urllib.error.HTTPError):
        client.chat([{"role": "user", "content": "hi"}], key="k", retries=1)
    assert calls["n"] == 1


def test_retryable_classification():
    assert client._retryable(OSError("x"))
    assert client._retryable(TimeoutError())
    assert client._retryable(urllib.error.HTTPError("u", 503, "x", {}, None))
    assert client._retryable(urllib.error.HTTPError("u", 429, "x", {}, None))
    assert not client._retryable(urllib.error.HTTPError("u", 400, "x", {}, None))
    assert not client._retryable(ValueError("bad"))
