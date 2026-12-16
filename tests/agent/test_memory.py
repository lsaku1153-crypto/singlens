from __future__ import annotations

import re

from analysis.agent import memory
from analysis.agent.loop import build_messages


def _turn(q: str, a: str = "答") -> list[dict]:
    return [{"role": "user", "content": q},
            {"role": "assistant", "content": a}]


def test_empty_history():
    assert memory.summarize([]) == ""
    assert memory.summarize(None) == ""


def test_short_history_has_no_prefix():
    hist = _turn("第一句怎么唱？") + _turn("第二句呢？")
    out = memory.summarize(hist)
    assert out == "第一句怎么唱？；第二句呢？"


def test_caps_total_length():
    hist = []
    for i in range(30):
        hist += _turn(f"这是第{i}个问题，用来把摘要撑长一点" * 2)
    out = memory.summarize(hist)
    assert len(out) <= memory.MAX_SUMMARY_CHARS + len("（更早的问题略）")
    assert out.startswith("（更早的问题略）")


def test_keeps_latest_drops_earliest():
    hist = []
    for i in range(20):
        hist += _turn(f"问题{i:02d}：这一句怎么处理")
    out = memory.summarize(hist)
    assert "问题19" in out
    assert "问题00" not in out


def test_summary_is_extractive_no_new_numbers():
    """摘要里的每个数字都必须来自用户原话 —— 这是不绕过校验的前提。"""
    hist = []
    for i in range(12):
        hist += _turn(f"第 {i} 句为什么低？我练了 {i * 2} 遍。")
    out = memory.summarize(hist)
    src = "".join(m["content"] for m in hist)
    assert set(re.findall(r"\d+", out)) <= set(re.findall(r"\d+", src))


def test_build_messages_keeps_recent_and_summarizes_older():
    hist = []
    for i in range(8):
        hist += _turn(f"问题{i}：这一句怎么唱", f"回答{i}")
    msgs = build_messages("现在问一句", hist)
    roles = [m["role"] for m in msgs]
    assert roles[0] == "system"
    assert roles[1] == "system"                 # 摘要单独一条
    assert "问题0" in msgs[1]["content"]
    assert "用户原话摘录" in msgs[1]["content"]
    assert "不要复述" in msgs[1]["content"]
    assert len(msgs) == 2 + memory.MAX_RECENT * 2 + 1
    assert msgs[-1] == {"role": "user", "content": "现在问一句"}
    # 最近一轮原文仍在
    assert msgs[-3]["content"] == "问题7：这一句怎么唱"


def test_build_messages_without_history():
    msgs = build_messages("就一句")
    assert [m["role"] for m in msgs] == ["system", "user"]
    assert msgs[-1]["content"] == "就一句"


def test_build_messages_ignores_bad_entries():
    hist = [{"role": "tool", "content": "x"}, {"foo": 1}, "not-a-dict",
            {"role": "user", "content": "有效问题"}]
    msgs = build_messages("现在", hist)
    assert [m["role"] for m in msgs] == ["system", "user", "user"]
    assert msgs[1]["content"] == "有效问题"


def test_build_messages_truncates_one_round():
    msgs = build_messages("问", _turn("很长" * 300))
    assert len(msgs[1]["content"]) <= 240
