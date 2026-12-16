"""Agent 运行回放的鉴权回归。

2026-11-14：`/api/agent/runs/{id}` 以前不在 `_AUTH_PRODUCT_PREFIXES` 里，
不登录也能读到 trace（问题原文、歌词、工具结果）。这条测试防止再漏回去。
"""
from __future__ import annotations

import pytest


def test_agent_trace_endpoint_requires_login(monkeypatch):
    monkeypatch.setenv("SINGLENS_AUTH", "1")
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from web import server

    # base_url 用回环地址：server 有一个"只响应本机/局域网地址"的守卫
    c = TestClient(server.app, base_url="http://127.0.0.1:8000")
    r = c.get("/api/agent/runs/run_whatever")
    assert r.status_code == 401, r.text


def test_agent_chat_endpoint_requires_login(monkeypatch):
    monkeypatch.setenv("SINGLENS_AUTH", "1")
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from web import server

    c = TestClient(server.app, base_url="http://127.0.0.1:8000")
    r = c.post("/api/session/sess_x/agent/chat", json={"message": "hi"})
    assert r.status_code == 401, r.text
