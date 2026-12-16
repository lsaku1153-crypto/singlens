"""PracticePlan 的 HTTP 确认入口与状态入口（真 FastAPI，内存/临时 SQLite）。"""
from __future__ import annotations

import pytest


def _report(devs=(80.0, 70.0)):
    segs = [{"ref_note_index": i, "pitch_cents_dev": d, "onset_dev_ms": 40.0}
            for i, d in enumerate(devs)]
    return {
        "segments": segs, "pitch": {"score": 71.0},
        "rhythm": {"score": 64.3, "tempo_ratio": 0.80},
        "expressiveness": {"score": 67.0, "dynamic_range": 10.0,
                           "onset_style": 95.0},
        "total": 62.0,
        "meta": {"reference_id": "REF_TWINKLE_6", "reference_title": "小星星"},
        "practice_card": {
            "available": True, "kind": "pitch_segment", "label": "第 1–2 个音",
            "focus": "这句偏低", "action": "先慢速唱这一小段",
            "done": "中位偏差到 30 音分内",
            "context": {"line_no": 1, "time": "00:01–00:02"},
            "segment": {"from": 0, "to": 1, "start_ms": 1000, "end_ms": 2000},
            "before": {"notes": 2, "pitch_median_abs": 75.0,
                       "onset_median": 40.0, "tempo_ratio": 0.80,
                       "dynamic_range": 10.0},
            "success": {"metric": "pitch_median_abs", "op": "lte",
                        "target": 30.0, "unit": "音分",
                        "label": "中位偏差到 30 音分内"},
        },
    }


def test_plan_start_and_get_endpoints(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from web import practice_store, server

    monkeypatch.setattr(practice_store, "DB_PATH", str(tmp_path / "api.db"))
    monkeypatch.setenv("SINGLENS_AUTH", "0")
    # 真实库由 templates 模块建 template 表；临时库补最小表供 _require_singer 查询。
    con = practice_store.connect()
    try:
        con.execute("CREATE TABLE IF NOT EXISTS template ("
                    "template_id TEXT PRIMARY KEY, singer_id TEXT, "
                    "source_session_uid TEXT)")
        con.commit()
    finally:
        con.close()
    practice_store.ensure_singer("S1", "测试")
    practice_store.save(_report(), singer_id="S1", session_uid="sess_plan_base",
                        mode="A", reference_id="REF_TWINKLE_6",
                        reference_title="小星星", created_at=100.0)
    c = TestClient(server.app, base_url="http://127.0.0.1:8000")
    r = c.post("/api/session/sess_plan_base/agent/plan/start", json={"singer_id": "S1"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    plan = body["data"]["plan"]
    assert plan["status"] == "active" and plan["attempt_count"] == 0
    got = c.get("/api/session/sess_plan_base/agent/plan?singer_id=S1")
    assert got.status_code == 200, got.text
    assert got.json()["data"]["available"] is True
    assert got.json()["data"]["plan"]["plan_id"] == plan["plan_id"]
    # 新报告（同一歌手、同一参考）保存后自动判定 → 状态接口看到 passed。
    practice_store.save(_report(devs=(20.0, 10.0)), singer_id="S1",
                        session_uid="sess_plan_next", mode="A",
                        reference_id="REF_TWINKLE_6", reference_title="小星星",
                        created_at=float(plan["created_at"]) + 5.0)
    after = c.get("/api/session/sess_plan_next/agent/plan?singer_id=S1")
    assert after.status_code == 200, after.text
    got_plan = after.json()["data"]["plan"]
    assert got_plan["status"] == "passed"
    assert got_plan["latest_attempt"]["passed"] is True
    assert got_plan["latest_attempt"]["session_uid"] == "sess_plan_next"
