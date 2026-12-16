"""两种报告形状各 5 条离线用例（共 10 条）。

为什么单列：60 条 golden set 用的是"有 2 句、有句级数据"的 fixture。
这一组把形状拆开，证明 Agent 在两种极端上都能答：
  · `report_no_phrases.json`：模式 A/B/C/D 的常见形状（只有逐音 + problems + 练习卡）；
  · `report_phrases.json`：模式 E 的歌曲形状（6 句歌词、句级分数、节拍、练习卡）。

用例不进 60 条 golden set，避免改写历史指标；`runner.script_for` 支持
每条用例覆盖工具参数（例如查第 3 句、搜"月亮"）。
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analysis.agent import client, loop, registry, verify          # noqa: E402
from analysis.agent.contracts import ToolContext                   # noqa: E402
from analysis.agent.eval.cases import c                           # noqa: E402
from analysis.agent.eval.runner import fact_ok, script_for        # noqa: E402

FIXTURES = os.path.join(ROOT, "tests", "fixtures")
REP_NO = json.load(open(os.path.join(FIXTURES, "report_no_phrases.json"),
                        encoding="utf-8"))
REP_PH = json.load(open(os.path.join(FIXTURES, "report_phrases.json"),
                        encoding="utf-8"))
CTX_NO = ToolContext(report=REP_NO, uid="sess_shape_nophrase")
CTX_PH = ToolContext(report=REP_PH, uid="sess_shape_phrases")


def _call(ctx, name, **kw):
    spec = registry.get(name)
    assert spec is not None, name
    return spec.handler(ctx, **kw)


def _with_args(case: dict, args: dict) -> dict:
    case["args"] = args
    return case


class Fake:
    def __init__(self, turns):
        self.turns = list(turns)

    def __call__(self, messages, **kw):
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


# ── 形状 A：没有句级数据 ─────────────────────────────────────

def test_no_phrase_tools_degrade():
    ov = _call(CTX_NO, "get_report_overview")
    assert len(ov["problems"]) == 2
    assert ov["problems"][0]["headline_numbers"] == [1, 6]
    assert ov["problems"][0]["note_from"] == 0
    g = _call(CTX_NO, "get_phrase", line_no=2)
    assert g["found"] is True and g["source"] == "practice_card"
    assert g["text"] == "一闪一闪亮晶晶"
    lp = _call(CTX_NO, "list_phrases")
    assert lp["count"] == 0 and lp["practice_line"]["line_no"] == 2
    assert _call(CTX_NO, "get_phrase", line_no=5)["found"] is False
    assert _call(CTX_NO, "search_lyrics", query="亮晶晶")["matches"] == []


def test_no_phrase_verify():
    calls = [{"name": "get_practice_card",
              "data": _call(CTX_NO, "get_practice_card")}]
    ok, why = verify.verify("先练第 2 句，00:03–00:04 那一段。", CTX_NO, calls)
    assert ok, why
    assert not verify.verify("第 5 句最好。", CTX_NO, [])[0]
    assert not verify.verify("00:59 那里抢拍了。", CTX_NO, [])[0]


# ── 形状 B：有句级/歌词的歌曲参考 ───────────────────────────

def test_phrase_tools_work():
    ov = _call(CTX_PH, "get_report_overview")
    assert ov["total"] == 68.4
    assert ov["problems"][0]["headline_numbers"] == [16, 22]
    g = _call(CTX_PH, "get_phrase", line_no=3)
    assert g["found"] is True and g.get("source") != "practice_card"
    assert g["text"] == "我的情也真"
    assert g["start_dev_ms"] == 420.0
    assert g["time"] == "00:13–00:17"
    worst = _call(CTX_PH, "list_phrases", order="worst", limit=3)
    assert worst["phrases"][0]["line_no"] == 3
    assert worst["phrases"][0]["score"] == 55.0
    hit = _call(CTX_PH, "search_lyrics", query="月亮")
    assert [m["line_no"] for m in hit["matches"]] == [5]
    assert hit["matches"][0]["time"] == "00:21"


def test_phrase_verify():
    calls = [
        {"name": "get_phrase", "data": _call(CTX_PH, "get_phrase", line_no=3)},
        {"name": "get_beat_diagnosis", "data": _call(CTX_PH, "get_beat_diagnosis")},
    ]
    ok, why = verify.verify("第 3 句进唱晚了 420 毫秒。", CTX_PH, calls)
    assert ok, why
    assert verify.verify("00:38 那一小节不稳。", CTX_PH, calls)[0]
    assert not verify.verify("第 9 句最好。", CTX_PH, calls)[0]
    assert not verify.verify("00:59 那里抢拍了。", CTX_PH, calls)[0]


# ── 10 条离线用例 ────────────────────────────────────────────

CASES_NO = [
    c("shape_overview", "哪几个音最需要改？", ["get_report_overview"],
      facts=("第 1–6 个音",),
      answer="第 1–6 个音整体高了约 61 音分，先放慢练。"),
    c("shape_problems", "第 8–10 个音怎么了？", ["get_report_overview"],
      facts=("第 8–10 个音",),
      answer="第 8–10 个音起唱偏晚约 120 毫秒，先跟拍子念哒。"),
    c("shape_card", "先练哪一句？", ["get_practice_card"],
      facts=("第 2 句",),
      answer="先练第 2 句，00:03–00:04 那一段。"),
    c("shape_beat", "拍子稳吗？", ["get_beat_diagnosis"],
      facts=("62",),
      answer="踩中率 62.0，先练 00:12 那一小节。"),
    c("shape_no_lines", "这次有句级分数吗？", ["list_phrases"],
      facts=(),
      answer="这一遍只有逐音对齐，没有句级分数。"),
]

CASES_PH = [
    c("shape_e_overview", "这次唱得怎么样？", ["get_report_overview"],
      facts=("第 3 句",),
      answer="总评 68.4，音准 72.1，先把第 3 句练稳。"),
    _with_args(
        c("shape_e_phrase", "第 3 句为什么低？", ["get_phrase"],
          facts=("420",),
          answer="第 3 句进唱晚了 420 毫秒，先让第一个字落准。"),
        {"get_phrase": {"line_no": 3}}),
    _with_args(
        c("shape_e_lyrics", "那句「月亮」怎么唱？", ["search_lyrics"],
          facts=("第 5 句",),
          answer="找到了第 5 句，00:21 开始，先练句首。"),
        {"search_lyrics": {"query": "月亮"}}),
    c("shape_e_beat", "节奏哪里不稳？", ["get_beat_diagnosis"],
      facts=("71.2",),
      answer="踩中率 71.2%，最不稳的是 00:38。"),
    c("shape_e_practice", "练哪一段？", ["get_practice_card"],
      facts=("第 3 句",),
      answer="先练第 3 句，00:13–00:17 那一段。"),
]


def _run_cases(monkeypatch, ctx, cases) -> int:
    for case in cases:
        fake = Fake(script_for(case)["turns"])
        monkeypatch.setattr(client, "chat_stream", fake)
        monkeypatch.setattr(client, "chat", fake)
        out = loop.run(ctx, case["question"], [], key="k", rule_answer="规则版。")
        assert out.mode in ("agent", "agent_repair"), (case["id"], out.stop_reason)
        ok, why = verify.verify(out.answer, ctx, out.tool_calls)
        assert ok, (case["id"], why)
        assert all(fact_ok(f, out.answer) for f in case["expect"]["facts"]), case["id"]
    return len(cases)


def test_offline_answers_survive_no_phrase_report(monkeypatch):
    assert _run_cases(monkeypatch, CTX_NO, CASES_NO) == 5


def test_offline_answers_survive_phrase_report(monkeypatch):
    assert _run_cases(monkeypatch, CTX_PH, CASES_PH) == 5


def test_ten_shape_cases():
    assert len(CASES_NO) + len(CASES_PH) == 10
    assert len({x["id"] for x in CASES_NO + CASES_PH}) == 10
