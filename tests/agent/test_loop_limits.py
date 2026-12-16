"""循环的边界：预算、tool_call_id、空回答、校验失败的可观测性。

这些用例都直接替换 `analysis.agent.client.chat`，不起假服务：
它们验的是"循环自己的决定"，不是 HTTP。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analysis.agent import client, loop                      # noqa: E402
from analysis.agent.contracts import Budget, ToolContext      # noqa: E402

REP = json.load(open(os.path.join(ROOT, "tests", "fixtures", "report_sample.json"),
                     encoding="utf-8"))
GOOD = "第 2 句开头晚了 734 毫秒，先把第一个字单独练五遍。"


class Fake:
    """按顺序返回预设 turns；记录每次请求的 messages 与 kwargs。"""

    def __init__(self, turns):
        self.turns = list(turns)
        self.seen: list[dict] = []

    def __call__(self, messages, **kw):
        self.seen.append({"messages": [dict(m) for m in messages], **kw})
        t = self.turns.pop(0) if self.turns else {"content": ""}
        msg = {"role": "assistant", "content": t.get("content", "")}
        if t.get("tool_calls"):
            msg["tool_calls"] = [{
                "id": c.get("id"),          # None 时由循环自己合成
                "type": "function",
                "function": {"name": c["name"],
                             "arguments": json.dumps(c.get("arguments") or {},
                                                     ensure_ascii=False)},
            } for c in t["tool_calls"]]
        if t.get("function_call"):
            msg["function_call"] = t["function_call"]
        return {"choices": [{"message": msg}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5,
                          "prompt_cache_hit_tokens": 4}}


@pytest.fixture
def fake(monkeypatch):
    def _install(turns):
        f = Fake(turns)
        # 主循环走流式；强制收口/重写走非流式。两条路都要接管。
        monkeypatch.setattr(client, "chat_stream", f)
        monkeypatch.setattr(client, "chat", f)
        return f
    return _install


def _run(question="第 2 句怎么唱？", budget=None, rule="规则版兜底。", emit=None):
    ctx = ToolContext(report=REP, singer_id="S1", uid="sess_test")
    return loop.run(ctx, question, [], key="k",
                    budget=budget or Budget(max_steps=6), rule_answer=rule,
                    emit=emit)


def test_tool_budget_is_checked_inside_the_batch(fake):
    """模型一次返 10 个调用时，上限 3 必须停在 3，不能先执行完再判断。"""
    fake([{"tool_calls": [{"name": "get_phrase", "arguments": {"line_no": 2}}] * 10},
          {"content": GOOD}])
    out = _run(budget=Budget(max_steps=6, max_tool_calls=3))
    assert len(out.tool_calls) == 3
    assert out.stop_reason == "budget_tools"


def test_tool_budget_keeps_tool_call_pairs_complete(fake):
    """截断后发给模型的 assistant.tool_calls 必须都有对应 tool 回复。"""
    f = fake([{"tool_calls": [{"name": "get_phrase", "arguments": {"line_no": 2}}] * 10},
              {"content": GOOD}])
    _run(budget=Budget(max_steps=6, max_tool_calls=3))
    messages = f.seen[-1]["messages"]
    assistant = [m for m in messages
                 if m["role"] == "assistant" and m.get("tool_calls")][-1]
    tool_ids = [m["tool_call_id"] for m in messages if m["role"] == "tool"]
    assert len(assistant["tool_calls"]) == 3
    assert [tc["id"] for tc in assistant["tool_calls"]] == tool_ids


def test_missing_tool_call_ids_are_synthesized_consistently(fake):
    """网关不给 id 时，assistant 与 tool 两侧必须是同一组、且不重复。"""
    f = fake([{"tool_calls": [{"name": "get_phrase", "arguments": {"line_no": 2}},
                              {"name": "get_report_overview"}]},
              {"content": GOOD}])
    out = _run(budget=Budget(max_steps=3))
    assert out.mode == "agent", out.stop_reason
    msgs = f.seen[-1]["messages"]
    assistant = [m for m in msgs
                 if m["role"] == "assistant" and m.get("tool_calls")][0]
    ids = [tc["id"] for tc in assistant["tool_calls"]]
    tool_ids = [m["tool_call_id"] for m in msgs if m["role"] == "tool"]
    assert len(set(ids)) == 2
    assert tool_ids == ids


def test_legacy_function_call_is_executed(fake):
    f = fake([{"function_call": {"name": "get_phrase",
                                 "arguments": json.dumps({"line_no": 2})}},
              {"content": GOOD}])
    out = _run()
    assert [c["name"] for c in out.tool_calls] == ["get_phrase"]
    assert out.mode == "agent", out.stop_reason
    assert f.seen[-1]  # 至少两轮


def test_empty_answer_is_not_reported_as_answered(fake):
    fake([{"content": ""}])
    out = _run(rule="规则版兜底。")
    assert out.stop_reason == "empty_answer"
    assert out.mode == "rule_fallback"
    assert out.answer == "规则版兜底。"


def test_verify_failure_records_reason_and_rejected_draft(fake):
    fake([{"tool_calls": [{"name": "get_phrase", "arguments": {"line_no": 2}}]},
          {"content": "第 2 句低了 35 音分。"},
          {"content": "第 2 句低了 35 音分。"}])
    out = _run(rule="第 2 句先练句首。")
    assert out.stop_reason == "verify_failed"
    assert "35" in out.verify_reason
    assert "35" in out.rejected_answer
    assert "35" not in out.answer


def test_forced_close_does_not_resend_tool_schemas(fake):
    f = fake([{"tool_calls": [{"name": "get_phrase", "arguments": {"line_no": 2}}]},
              {"content": GOOD}])
    out = _run(budget=Budget(max_steps=1))
    assert out.stop_reason == "budget_steps"
    assert out.answer
    assert f.seen[-1].get("tools") is None


def test_usage_records_cache_hit_tokens(fake):
    fake([{"content": "先按报告里的练习卡单独练这一句。"}])
    out = _run()
    assert out.usage.get("cache_hit_tokens") == 4


def test_deadline_stops_before_the_next_step(monkeypatch):
    """预算 0.2s、模型睡 0.3s：下一轮不能再发起，终止原因必须是 deadline。"""
    def slow(messages, **kw):
        time.sleep(0.3)
        return {"choices": [{"message": {
            "role": "assistant", "content": "",
            "tool_calls": [{"id": "c1", "type": "function",
                            "function": {"name": "get_report_overview",
                                         "arguments": "{}"}}]}}],
            "usage": {}}

    monkeypatch.setattr(client, "chat_stream", slow)
    monkeypatch.setattr(client, "chat", slow)
    out = _run(budget=Budget(max_steps=6, deadline_s=0.2))
    assert out.stop_reason == "deadline"
    assert out.answer == "规则版兜底。"


def test_first_delta_latency_is_recorded(monkeypatch):
    """交付延迟 = 校验后最终答案 delta 发出时间；未校验的原始 token 不计入。"""
    def streaming(messages, **kw):
        cb = kw.get("on_delta")
        if callable(cb):
            cb("第 2 句")
            cb("开头晚了 734 毫秒。")
        return {"choices": [{"message": {
            "role": "assistant", "content": GOOD}}], "usage": {}}

    monkeypatch.setattr(client, "chat_stream", streaming)
    monkeypatch.setattr(client, "chat", streaming)
    out = _run()
    assert isinstance(out.first_delta_ms, int)
    assert 0 <= out.first_delta_ms <= out.latency_ms


def test_rejected_draft_never_reaches_delta_stream(monkeypatch):
    """模型原始 token 先缓冲；被拒草稿不能以 delta 到达前端。"""
    emitted: list[tuple[str, dict]] = []
    turns = [
        {"tool_calls": [{"name": "get_phrase", "arguments": {"line_no": 2}}]},
        {"content": "第 2 句低了 35 音分。"},
        {"content": GOOD},
    ]

    def streaming(messages, **kw):
        turn = turns.pop(0)
        text = turn.get("content", "")
        cb = kw.get("on_delta")
        if callable(cb) and text:
            for ch in text:
                cb(ch)
        msg = {"role": "assistant", "content": text}
        if turn.get("tool_calls"):
            msg["tool_calls"] = [{
                "id": f"c{i}", "type": "function",
                "function": {"name": tc["name"],
                             "arguments": json.dumps(tc.get("arguments") or {})},
            } for i, tc in enumerate(turn["tool_calls"])]
        return {"choices": [{"message": msg}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5}}

    monkeypatch.setattr(client, "chat_stream", streaming)
    monkeypatch.setattr(client, "chat", streaming)
    out = _run(emit=lambda event, data: emitted.append((event, data)))
    deltas = [d["text"] for e, d in emitted if e == "delta"]
    assert out.mode == "agent_repair"
    assert "35" not in "".join(deltas)
    assert deltas == [GOOD]
    assert out.first_delta_ms is not None


def test_cancel_event_stops_before_next_model_call(monkeypatch):
    """客户端断开后设置取消标记：不再发起下一轮模型调用或强制收口。"""
    calls: list[int] = []
    cancel = threading.Event()

    def stream(messages, **kw):
        calls.append(1)
        cancel.set()
        return {"choices": [{"message": {
            "role": "assistant", "content": "",
            "tool_calls": [{"id": "c1", "type": "function",
                            "function": {"name": "get_phrase",
                                         "arguments": '{"line_no": 2}'}}]}}],
            "usage": {}}

    monkeypatch.setattr(client, "chat_stream", stream)
    monkeypatch.setattr(client, "chat", stream)
    ctx = ToolContext(report=REP, singer_id="S1", uid="sess_test")
    out = loop.run(ctx, "第 2 句怎么唱？", [], key="k", rule_answer="规则版兜底。",
                   cancel_event=cancel)
    assert out.stop_reason == "cancelled"
    assert len(calls) == 1
    assert out.mode == "rule_fallback"
