"""Agent 后台运行的生命周期：并发位跟线程走，不跟 HTTP 连接走。"""
from __future__ import annotations

import asyncio
import threading

import pytest

from web import agent_api, agent_limit


@pytest.fixture(autouse=True)
def _clean_limit():
    agent_limit.reset()
    yield
    agent_limit.reset()


def test_limit_is_held_until_background_thread_completes(monkeypatch):
    started = threading.Event()
    finish = threading.Event()

    def slow_run(*args, **kwargs):
        started.set()
        if not finish.wait(3):
            raise TimeoutError("test worker never finished")
        return {"ok": True}

    monkeypatch.setattr(agent_api.loop, "run", slow_run)

    async def scenario():
        assert agent_limit.acquire("u")[0] is True
        task = agent_api._start_limited_run(
            None, "问一句", [], key="k", rule_answer="规则版。",
            emit=lambda *a: None, cancel_event=threading.Event())
        for _ in range(100):
            if started.is_set():
                break
            await asyncio.sleep(0.01)
        assert started.is_set()
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(asyncio.shield(task), 0.05)
        # 等待者已超时，但后台线程还在跑：并发位不能释放。
        assert agent_limit.snapshot()["active"] == 1
        finish.set()
        await asyncio.wait_for(task, 1)
        assert agent_limit.snapshot()["active"] == 0

    asyncio.run(scenario())
