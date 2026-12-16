"""多轮：上一轮回答要不要带、更早的轮怎么压、重复问题会不会问两遍。"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analysis.agent import client, loop                          # noqa: E402
from analysis.agent.contracts import ToolContext                 # noqa: E402

REP = json.load(open(os.path.join(ROOT, "tests", "fixtures",
                                  "report_sample.json"), encoding="utf-8"))
GOOD = "第 2 句开头晚了 734 毫秒，先把第一个字单独练五遍。"


class Fake:
    def __init__(self, turns):
        self.turns = list(turns)
        self.seen: list[dict] = []

    def __call__(self, messages, **kw):
        self.seen.append({"messages": [dict(m) for m in messages]})
        t = self.turns.pop(0) if self.turns else {"content": ""}
        msg = {"role": "assistant", "content": t.get("content", "")}
        if t.get("tool_calls"):
            msg["tool_calls"] = [{
                "id": f"c{i}", "type": "function",
                "function": {"name": tc["name"],
                             "arguments": json.dumps(tc.get("arguments") or {},
                                                     ensure_ascii=False)},
            } for i, tc in enumerate(t["tool_calls"])]
        return {"choices": [{"message": msg}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


def _run(monkeypatch, turns, question, history):
    fake = Fake(turns)
    monkeypatch.setattr(client, "chat_stream", fake)
    monkeypatch.setattr(client, "chat", fake)
    ctx = ToolContext(report=REP, uid="sess_multi")
    out = loop.run(ctx, question, history, key="k", rule_answer="规则版。")
    return out, fake.seen[0]["messages"]


def test_second_turn_sees_previous_answer(monkeypatch):
    hist = [{"role": "user", "content": "第 2 句怎么唱？"},
            {"role": "assistant", "content": GOOD}]
    turns = [
        {"tool_calls": [{"name": "get_phrase", "arguments": {"line_no": 2}}]},
        {"content": GOOD},
    ]
    out, msgs = _run(monkeypatch, turns, "那第 1 句呢？", hist)
    blob = json.dumps(msgs, ensure_ascii=False)
    assert "734" in blob, "上一轮回答要进上下文"
    assert "那第 1 句呢" in blob
    assert out.answer == GOOD


def test_older_turns_are_summarized_and_bounded(monkeypatch):
    hist = []
    for i in range(6):
        hist += [{"role": "user", "content": f"问题{i}：这句怎么唱"},
                 {"role": "assistant", "content": f"回答{i}"}]
    _out, msgs = _run(monkeypatch, [{"content": GOOD}], "现在问一句", hist)
    systems = [m for m in msgs if m["role"] == "system"]
    assert len(systems) == 2
    assert "用户原话摘录" in systems[1]["content"]
    assert "问题0" in systems[1]["content"]
    # system + 最近 4 轮 + 本轮问题
    assert len(msgs) <= 2 + 4 * 2 + 1
    assert msgs[-1] == {"role": "user", "content": "现在问一句"}


def test_trailing_duplicate_question_is_dropped(monkeypatch):
    """报告页旧实现会把本轮问题先 push 进 history —— 不能问两遍。"""
    hist = [{"role": "assistant", "content": "上一轮回答"},
            {"role": "user", "content": "第 2 句怎么唱？"}]
    _out, msgs = _run(monkeypatch, [{"content": GOOD}],
                      "（我指的是第 2 句）第 2 句怎么唱？", hist)
    asks = [m for m in msgs if m["role"] == "user"
            and "第 2 句怎么唱" in str(m.get("content"))]
    assert len(asks) == 1, asks
