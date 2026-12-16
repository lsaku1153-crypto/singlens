from __future__ import annotations

import json
import os

import pytest

from analysis.agent import registry
from analysis.agent.contracts import ToolContext

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REP = json.load(open(os.path.join(ROOT, "tests", "fixtures", "report_sample.json"),
                     encoding="utf-8"))


@pytest.fixture
def ctx():
    return ToolContext(report=REP, singer_id="S1", uid="sess_x")


def call(ctx, name, **kw):
    spec = registry.get(name)
    assert spec is not None, name
    return spec.handler(ctx, **kw)


def test_overview_has_scores(ctx):
    out = call(ctx, "get_report_overview")
    assert out["pitch"]["score"] == 71.0
    assert out["rhythm"]["score"] == 64.3
    assert out["alignment_ratio"] == 0.8
    assert out["low_alignment_confidence"] is False


def test_overview_marks_unassessed_when_alignment_low():
    rep = dict(REP)
    rep["meta"] = {**REP["meta"], "align": {"align_ratio": 0.42}}
    out = call(ToolContext(report=rep), "get_report_overview")
    assert out["total"] is None
    assert out["rhythm"]["score"] is None
    assert out["low_alignment_confidence"] is True
    assert "未评估" in out["note"]


def test_list_phrases_worst_first(ctx):
    out = call(ctx, "list_phrases", order="worst", limit=2)
    assert out["count"] == 2
    assert out["phrases"][0]["line_no"] == 2      # 31 分那句
    assert out["phrases"][0]["score"] == 31.0
    assert out["phrases"][1]["line_no"] == 1


def test_list_phrases_best_and_time(ctx):
    best = call(ctx, "list_phrases", order="best", limit=1)
    assert best["phrases"][0]["line_no"] == 1
    by_time = call(ctx, "list_phrases", order="time", limit=2)
    assert [p["line_no"] for p in by_time["phrases"]] == [1, 2]


def test_get_phrase_missing_is_not_error(ctx):
    out = call(ctx, "get_phrase", line_no=99)
    assert out["found"] is False
    assert "没有第 99 句" in out["note"]


def test_get_phrase_detail(ctx):
    out = call(ctx, "get_phrase", line_no=2)
    assert out["found"] is True
    assert out["start_dev_ms"] == 734.0
    assert out["duration_ratio"] == 0.83
    assert out["notes"][0]["pitch_cents"] == -90.0
    assert out["time"] == "00:03–00:04"


def test_search_lyrics_found_and_missing(ctx):
    hit = call(ctx, "search_lyrics", query="第二句")
    assert [m["line_no"] for m in hit["matches"]] == [2]
    miss = call(ctx, "search_lyrics", query="不存在的词")
    assert miss["matches"] == []
    assert "不要假设" in miss["note"]


def test_get_phrase_falls_back_to_practice_card_line():
    """没有句级分数时，练习卡指到的那一句仍然是可用的行级证据。"""
    rep = {"rhythm": {}, "total": 60,
           "practice_card": {"context": {"line_no": 3, "line": "测试那一句"},
                             "segment": {"start_ms": 30000, "end_ms": 35000}}}
    ctx = ToolContext(report=rep)
    out = call(ctx, "get_phrase", line_no=3)
    assert out["found"] is True
    assert out["source"] == "practice_card"
    assert out["text"] == "测试那一句"
    assert out["time"] == "00:30–00:35"
    miss = call(ctx, "get_phrase", line_no=1)
    assert miss["found"] is False
    assert "练习卡" in miss["note"]


def test_list_phrases_points_at_practice_card_when_no_rows():
    rep = {"rhythm": {}, "total": 60,
           "practice_card": {"context": {"line_no": 3, "line": "测试那一句"},
                             "segment": {"start_ms": 30000, "end_ms": 35000}}}
    out = call(ToolContext(report=rep), "list_phrases")
    assert out["count"] == 0
    assert out["practice_line"]["line_no"] == 3


def test_beat_and_card(ctx):
    beat = call(ctx, "get_beat_diagnosis")
    assert beat["available"] is True
    assert beat["worst_bars"][0]["time"] == "00:37"
    assert beat["hit_rate"] == 67.9
    card = call(ctx, "get_practice_card")
    assert card["available"] is True
    assert card["line_no"] == 2
    assert card["time"] == "00:03–00:04"
    # 时长必须由工具算好：模型自己 end-start 会得到不在数据里的数字
    assert card["duration_ms"] == 1600
    assert card["duration_s"] == 1.6


def test_overview_exposes_problem_segments(ctx):
    """没有句级数据的报告（模式 A/B/C/D）靠 problems 才能说"哪里不对"。"""
    out = call(ctx, "get_report_overview")
    assert out["problems"], out
    first = out["problems"][0]
    assert first["headline"] == "第 2 句偏低"
    assert first["note_from"] == 2 and first["note_to"] == 4
    raw = json.dumps(out, ensure_ascii=False)
    assert len(raw.encode("utf-8")) <= 4096


def test_profile_without_service_is_graceful(ctx):
    out = call(ctx, "get_profile")
    assert out["available"] is False
    assert "没有画像服务" in out["note"]


def test_profile_with_fake_service(ctx):
    ctx.services["portrait_brief"] = lambda sid: {
        "goal": "想更稳", "dislikes": ["不要太油"], "confidence": "medium"}
    out = call(ctx, "get_profile")
    assert out["available"] is True
    assert out["goal"] == "想更稳"
    assert "不是本次测量" in out["note"]


def test_recommendations_with_fake_service(ctx):
    ctx.services["recommend"] = lambda sid, limit: {
        "items": [{"title": "小星星", "fit": "inside"}], "reason": "",
        "disclaimer": "不按分数排名"}
    out = call(ctx, "get_recommendations", limit=1)
    assert out["available"] is True
    assert out["items"][0]["title"] == "小星星"


def test_propose_preference_never_saves(ctx):
    out = call(ctx, "propose_preference", text="我更喜欢克制抒情")
    assert out["saved"] is False
    assert out["proposal"] == "我更喜欢克制抒情"


def test_all_results_fit_context_budget(ctx):
    """单工具结果必须 ≤4KB，否则多轮下来上下文会炸。"""
    for name, kw in (("get_report_overview", {}), ("list_phrases", {"limit": 10}),
                     ("get_beat_diagnosis", {}), ("get_practice_card", {}),
                     ("get_phrase", {"line_no": 2}),
                     ("search_lyrics", {"query": "第二句"})):
        raw = json.dumps(call(ctx, name, **kw), ensure_ascii=False)
        assert len(raw.encode("utf-8")) <= 4096, name


def test_practice_card_label_numbers_are_whitelisted():
    """真实报告卡标签是"第 15–17 个音"，模型引用它不能被判编造。"""
    from analysis.agent import verify

    rep = {"total": 60,
           "practice_card": {"available": True, "kind": "pitch_segment",
                             "label": "第 15–17 个音",
                             "context": {"line_no": 3, "line": "测试歌词第3句"},
                             "segment": {"start_ms": 35000, "end_ms": 35700}}}
    ctx = ToolContext(report=rep)
    card = call(ctx, "get_practice_card")
    assert card["label_numbers"] == [15, 17]
    ok, why = verify.verify("先练第 15–17 个音，00:35 那一段。", ctx,
                            [{"name": "get_practice_card", "data": card}])
    assert ok, why
