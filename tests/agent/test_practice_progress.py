"""PracticePlan 闭环的纯领域逻辑（不依赖数据库/HTTP/模型）。"""
from __future__ import annotations

from analysis import practice_progress as pp


def _report(devs=(80.0, 70.0), *, tempo_ratio=0.80, dynamic_range=10.0,
            onset_style=95.0, success=None, before=None):
    segs = [{"ref_note_index": i, "pitch_cents_dev": d, "onset_dev_ms": 40.0}
            for i, d in enumerate(devs)]
    card = {
        "available": True,
        "kind": "pitch_segment",
        "label": "第 1–2 个音",
        "focus": "这句整体偏低",
        "action": "先慢速唱这一小段",
        "steps": ["先慢速唱这一小段", "再跟原速"],
        "done": "中位偏差降到 30 音分以内",
        "context": {"line_no": 1, "line": "测试歌词", "time": "00:01–00:02"},
        "segment": {"from": 0, "to": 1, "start_ms": 1000, "end_ms": 2000},
        "before": before if before is not None else {
            "notes": 2, "pitch_median_abs": 75.0, "pitch_hit_25": 0.0,
            "pitch_hit_50": 0.0, "onset_median": 40.0,
            "tempo_ratio": tempo_ratio, "dynamic_range": dynamic_range,
        },
        "success": success if success is not None else {
            "metric": "pitch_median_abs", "op": "lte", "target": 30.0,
            "unit": "音分", "label": "中位偏差降到 30 音分以内",
        },
    }
    return {
        "segments": segs,
        "rhythm": {"tempo_ratio": tempo_ratio},
        "expressiveness": {"dynamic_range": dynamic_range,
                           "onset_style": onset_style},
        "practice_card": card,
        "meta": {"reference_id": "REF_TWINKLE_6", "reference_title": "小星星"},
    }


def test_snapshot_captures_target_before_and_measurable_success():
    plan = pp.snapshot_plan(
        _report(), baseline_uid="sess_base", singer_id="S1",
        reference_id="REF_TWINKLE_6", reference_title="小星星", now=100.0)
    assert plan is not None
    assert plan["baseline_uid"] == "sess_base"
    assert plan["reference_id"] == "REF_TWINKLE_6"
    assert plan["target"]["label"] == "第 1–2 个音"
    assert plan["target"]["label_numbers"] == [1, 2]   # 给回答引用编号的数字授权
    assert plan["target"]["from"] == 0 and plan["target"]["to"] == 1
    assert "测试歌词" not in str(plan)       # 计划不持久化歌词原文
    assert plan["before"]["pitch_median_abs"] == 75.0
    assert plan["success"]["metric"] == "pitch_median_abs"
    assert plan["action"] == "先慢速唱这一小段"
    assert plan["created_at"] == 100.0


def test_snapshot_rejects_cards_without_a_quantitative_goal_or_reference():
    r = _report(success={})
    assert pp.snapshot_plan(r, baseline_uid="s", singer_id="S1",
                            reference_id="REF", reference_title="") is None
    r = _report()
    r["practice_card"]["segment"].pop("from")
    assert pp.snapshot_plan(r, baseline_uid="s", singer_id="S1",
                            reference_id="REF", reference_title="") is None
    assert pp.snapshot_plan(_report(), baseline_uid="s", singer_id="S1",
                            reference_id="", reference_title="") is None


def test_evaluate_attempt_passes_when_target_is_met():
    plan = pp.snapshot_plan(_report(), baseline_uid="sess_base", singer_id="S1",
                            reference_id="REF_TWINKLE_6", reference_title="小星星", now=100.0)
    attempt = pp.evaluate_attempt(plan, _report(devs=(20.0, 10.0)),
                                  attempt_uid="sess_next", created_at=200.0)
    assert attempt["passed"] is True
    assert attempt["metrics"]["pitch_median_abs"] == 15.0
    change = attempt["changes"]["pitch_median_abs"]
    assert change["before"] == 75.0 and change["after"] == 15.0
    assert change["delta"] == -60.0
    assert attempt["session_uid"] == "sess_next"
    assert attempt["created_at"] == 200.0


def test_evaluate_attempt_fails_when_target_is_not_met():
    plan = pp.snapshot_plan(_report(), baseline_uid="sess_base", singer_id="S1",
                            reference_id="REF_TWINKLE_6", reference_title="小星星", now=100.0)
    attempt = pp.evaluate_attempt(plan, _report(devs=(50.0, 60.0)),
                                  attempt_uid="sess_next")
    assert attempt["passed"] is False
    assert attempt["metrics"]["pitch_median_abs"] == 55.0


def test_evaluate_attempt_is_unmeasured_when_target_notes_have_no_values():
    plan = pp.snapshot_plan(_report(), baseline_uid="sess_base", singer_id="S1",
                            reference_id="REF_TWINKLE_6", reference_title="小星星", now=100.0)
    r = _report(devs=(20.0, 10.0))
    for s in r["segments"]:
        s["pitch_cents_dev"] = None
    attempt = pp.evaluate_attempt(plan, r, attempt_uid="sess_next")
    assert attempt["passed"] is None
