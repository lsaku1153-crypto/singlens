"""PracticePlan 服务端闭环：提案→确认落库→同参考新报告自动判定→读取结果。"""
from __future__ import annotations

import copy

import pytest

from analysis.practice_progress import snapshot_plan


def _report(devs=(80.0, 70.0)):
    segs = [{"ref_note_index": i, "pitch_cents_dev": d, "onset_dev_ms": 40.0}
            for i, d in enumerate(devs)]
    return {
        "segments": segs,
        "pitch": {"score": 71.0}, "rhythm": {"score": 64.3, "tempo_ratio": 0.80},
        "expressiveness": {"score": 67.0, "dynamic_range": 10.0,
                           "onset_style": 95.0},
        "total": 62.0,
        "meta": {"reference_id": "REF_TWINKLE_6", "reference_title": "小星星"},
        "practice_card": {
            "available": True, "kind": "pitch_segment", "label": "第 1–2 个音",
            "focus": "这句偏低", "action": "先慢速唱这一小段",
            "steps": ["先慢速唱这一小段", "再跟原速"],
            "done": "中位偏差到 30 音分内",
            "context": {"line_no": 1, "line": "测试歌词", "time": "00:01–00:02"},
            "segment": {"from": 0, "to": 1, "start_ms": 1000, "end_ms": 2000},
            "before": {"notes": 2, "pitch_median_abs": 75.0,
                       "pitch_hit_25": 0.0, "pitch_hit_50": 0.0,
                       "onset_median": 40.0, "tempo_ratio": 0.80,
                       "dynamic_range": 10.0},
            "success": {"metric": "pitch_median_abs", "op": "lte",
                        "target": 30.0, "unit": "音分",
                        "label": "中位偏差到 30 音分内"},
        },
    }


@pytest.fixture
def stores(tmp_path, monkeypatch):
    from web import practice_store, practice_plan_store
    monkeypatch.setattr(practice_store, "DB_PATH", str(tmp_path / "practice.db"))
    monkeypatch.setattr(practice_store, "_cleanup_backing", lambda: None)
    # 删除计划同时清理会话时，真实库还有 templates 表；临时库补一个最小版本。
    con = practice_store.connect()
    try:
        con.execute("CREATE TABLE IF NOT EXISTS template ("
                    "template_id TEXT PRIMARY KEY, singer_id TEXT, "
                    "source_session_uid TEXT)")
        con.commit()
    finally:
        con.close()
    return practice_store, practice_plan_store


def _save_baseline(store):
    store.save(_report(), singer_id="S1", session_uid="sess_base", mode="A",
               reference_id="REF_TWINKLE_6", reference_title="小星星",
               created_at=100.0)


def test_proposal_is_not_persisted_until_user_confirms(stores):
    store, plans = stores
    _save_baseline(store)
    res = plans.proposal_for_session("sess_base", "S1", _report())
    assert res["available"] is True and res["saved"] is False
    assert res["proposal"]["target"]["label"] == "第 1–2 个音"
    assert res["proposal"]["success"]["target"] == 30.0
    assert not plans.list_plans("S1")          # 没有偷偷落库


def test_confirmed_plan_is_persisted_and_supersedes_old_active(stores):
    store, plans = stores
    _save_baseline(store)
    p1 = plans.start_plan("sess_base", "S1", _report(), now=200.0)
    assert p1["status"] == "active" and p1["attempt_count"] == 0
    assert p1["plan_id"].startswith("pp_")
    assert "同一首参考" in p1["next_action"]
    assert "测试歌词" not in str(p1)
    p2 = plans.start_plan("sess_base", "S1", _report(), now=201.0)
    assert p2["plan_id"] != p1["plan_id"]
    assert plans.get_plan(p1["plan_id"])["status"] == "superseded"


def test_already_met_card_is_not_proposed_or_started(stores):
    store, plans = stores
    _save_baseline(store)
    rep = _report(devs=(20.0, 10.0))
    rep["practice_card"]["before"]["pitch_median_abs"] = 15.0
    assert plans.proposal_for_session("sess_base", "S1", rep)["available"] is False
    with pytest.raises(ValueError):
        plans.start_plan("sess_base", "S1", rep)


def test_new_report_on_same_reference_is_evaluated_and_marks_passed(stores):
    store, plans = stores
    _save_baseline(store)
    p = plans.start_plan("sess_base", "S1", _report(), now=200.0)
    # 保存新的同参考报告 → practice_store 自动通知计划服务复测。
    store.save(_report(devs=(20.0, 10.0)), singer_id="S1",
               session_uid="sess_next", mode="A", reference_id="REF_TWINKLE_6",
               reference_title="小星星", created_at=300.0)
    after = plans.status_for_session("sess_next", "S1", _report(devs=(20.0, 10.0)))
    assert after["available"] is True
    assert after["plan"]["plan_id"] == p["plan_id"]
    assert after["plan"]["status"] == "passed"
    assert after["plan"]["attempt_count"] == 1
    assert after["plan"]["latest_attempt"]["passed"] is True
    assert after["plan"]["attempts"][0]["session_uid"] == "sess_next"


def test_failed_attempt_keeps_plan_active_and_other_reference_is_ignored(stores):
    store, plans = stores
    _save_baseline(store)
    p = plans.start_plan("sess_base", "S1", _report(), now=200.0)
    # 不同参考（例如为微练习新建的短模板）不算同一计划的一次尝试。
    store.save(_report(devs=(20.0, 10.0)), singer_id="S1",
               session_uid="sess_other_ref", mode="B",
               reference_id="tpl_other", reference_title="另一首", created_at=250.0)
    assert plans.get_plan(p["plan_id"])["status"] == "active"
    assert plans.get_plan(p["plan_id"])["attempt_count"] == 0
    # 同一参考但未达标 → active，记录一次失败和确定性下一步。
    store.save(_report(devs=(50.0, 60.0)), singer_id="S1",
               session_uid="sess_fail", mode="A", reference_id="REF_TWINKLE_6",
               reference_title="小星星", created_at=300.0)
    got = plans.get_plan(p["plan_id"])
    assert got["status"] == "active"
    assert got["latest_attempt"]["passed"] is False
    assert "还没达标" in got["next_action"]


def test_resaving_attempt_does_not_duplicate_it(stores):
    store, plans = stores
    _save_baseline(store)
    plans.start_plan("sess_base", "S1", _report(), now=200.0)
    store.save(_report(devs=(50.0, 60.0)), singer_id="S1", session_uid="sess_fail",
               mode="A", reference_id="REF_TWINKLE_6", created_at=300.0)
    store.save(_report(devs=(50.0, 60.0)), singer_id="S1", session_uid="sess_fail",
               mode="A", reference_id="REF_TWINKLE_6", created_at=300.0)
    p = plans.status_for_session("sess_fail", "S1")["plan"]
    assert p["attempt_count"] == 1


def test_plan_status_unavailable_without_any_plan(stores):
    store, plans = stores
    _save_baseline(store)
    res = plans.status_for_session("sess_base", "S1")
    assert res["available"] is False
    assert "没有" in res["note"]


def test_strategy_lifecycle_delete_removes_plan(stores):
    store, plans = stores
    _save_baseline(store)
    plans.start_plan("sess_base", "S1", _report(), now=200.0)
    assert len(plans.list_plans("S1")) == 1
    store.delete_session("sess_base")
    assert len(plans.list_plans("S1")) == 0
