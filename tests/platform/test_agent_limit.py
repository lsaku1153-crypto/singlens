"""Agent 追问限流：窗口次数 + 并发上限。"""
from __future__ import annotations

import pytest

from web import agent_limit


@pytest.fixture(autouse=True)
def _clean():
    agent_limit.reset()
    yield
    agent_limit.reset()


def test_window_limit(monkeypatch):
    monkeypatch.setattr(agent_limit, "MAX_RUNS", 2)
    monkeypatch.setattr(agent_limit, "MAX_ACTIVE", 10)
    assert agent_limit.acquire("u")[0] is True
    assert agent_limit.acquire("u")[0] is True
    ok, why, retry = agent_limit.acquire("u")
    assert ok is False
    assert retry >= 1
    assert "频繁" in why
    agent_limit.release()
    agent_limit.release()


def test_active_limit(monkeypatch):
    monkeypatch.setattr(agent_limit, "MAX_ACTIVE", 1)
    monkeypatch.setattr(agent_limit, "MAX_RUNS", 10)
    assert agent_limit.acquire("a")[0] is True
    ok, why, _retry = agent_limit.acquire("b")
    assert ok is False and "同时" in why
    agent_limit.release()
    assert agent_limit.acquire("b")[0] is True
    agent_limit.release()


def test_release_is_idempotent():
    agent_limit.release()
    agent_limit.release()
    assert agent_limit.snapshot()["active"] == 0
