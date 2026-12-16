"""服务端 PracticePlan 状态机（SQLite）。

一个计划只做三件事：
  1. `proposal_for_session`：从当前报告的可量化练习卡生成提案（不落库、不调模型）；
  2. `start_plan`：用户确认后才落库，并替代同歌手/同参考的旧 active 计划；
  3. `on_report_saved`：同歌手、同参考的新报告保存后，在同一参考音段上复测；
     达标→passed；未达标/没测到→保留 active 并追加一次 attempt。

跨参考（包括微练习新建的短模板）不做比较：指标不是同一把尺。模型只读这里的
结构化结果，不负责计算分数；唯一判定在 `analysis.practice_progress`。
"""
from __future__ import annotations

import json
import time
import uuid

from analysis import practice_progress as pp
from web import practice_store


class PlanUnavailable(ValueError):
    """当前报告没有可执行/可比较的练习计划。"""


def _row_to_plan(row) -> dict:
    plan = json.loads(row["plan_json"] or "{}")
    try:
        attempts = json.loads(row["attempts_json"] or "[]")
    except (TypeError, ValueError):
        attempts = []
    status = row["status"]
    return {
        "plan_id": row["plan_id"],
        "status": status,
        "baseline_uid": row["baseline_uid"],
        "reference_id": row["reference_id"] or plan.get("reference_id") or "",
        "reference_title": plan.get("reference_title") or "",
        "target": plan.get("target") or {},
        "action": plan.get("action") or "",
        "success": plan.get("success") or {},
        "before": plan.get("before") or {},
        "attempts": attempts,
        "attempt_count": len(attempts),
        "latest_attempt": attempts[-1] if attempts else None,
        "next_action": pp.next_action(status, attempts),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _get_row(plan_id: str):
    con = practice_store.connect()
    try:
        return con.execute("SELECT * FROM practice_plan_state WHERE plan_id=?",
                           (plan_id,)).fetchone()
    finally:
        con.close()


def get_plan(plan_id: str) -> dict | None:
    row = _get_row(plan_id)
    return _row_to_plan(row) if row else None


def list_plans(singer_id: str) -> list[dict]:
    con = practice_store.connect()
    try:
        rows = con.execute(
            "SELECT * FROM practice_plan_state WHERE singer_id=? "
            "ORDER BY created_at DESC, rowid DESC", (singer_id,)).fetchall()
    finally:
        con.close()
    return [_row_to_plan(r) for r in rows]


def _session_identity(session_uid: str, singer_id: str = "", report: dict | None = None):
    sess = practice_store.get_session(session_uid) or {}
    rep = report or {}
    meta = rep.get("meta") if isinstance(rep.get("meta"), dict) else {}
    sid = singer_id or sess.get("singer_id") or ""
    ref = sess.get("reference_id") or meta.get("reference_id") or ""
    title = sess.get("reference_title") or meta.get("reference_title") or ""
    return sid, ref, title


def proposal_for_session(session_uid: str, singer_id: str, report: dict) -> dict:
    """返回一个不落库的计划提案（给 Agent 工具 / 报告页确认按钮）。"""
    sid, ref, title = _session_identity(session_uid, singer_id, report)
    if not sid or not ref:
        return {"available": False, "saved": False,
                "note": "当前报告缺少演唱者或参考曲目身份，不能建立可复测的练习计划。"}
    snap = pp.snapshot_plan(
        report, baseline_uid=session_uid, singer_id=sid,
        reference_id=ref, reference_title=title)
    if snap is None:
        return {"available": False, "saved": False,
                "note": "当前报告没有可量化的练习卡（缺少目标段或成功标准），不能定计划。"}
    if pp.check_success(snap["before"], snap["success"]) is True:
        return {"available": False, "saved": False,
                "note": "当前最该练的这一段按报告标准已经达标，不需要再定新计划。"}
    return {
        "available": True,
        "saved": False,
        "proposal": {**snap, "target": {**snap["target"],
                                        "time": snap["target"].get("time")}},
        "note": ("仅提案，尚未保存。用户确认后才会落库。"
                 "开始后要用同一首参考完整重唱一遍；新报告保存后自动判定，"
                 "不拿新参考/短模板的分数硬比。"),
    }


def start_plan(session_uid: str, singer_id: str, report: dict,
               *, now: float | None = None) -> dict:
    """用户确认「开始这个计划」：落库为 active，并替代同参考的旧 active。"""
    sid, ref, title = _session_identity(session_uid, singer_id, report)
    if not sid or not ref:
        raise PlanUnavailable("当前报告缺少演唱者或参考曲目身份，不能建立计划。")
    snap = pp.snapshot_plan(
        report, baseline_uid=session_uid, singer_id=sid,
        reference_id=ref, reference_title=title, now=now)
    if snap is None:
        raise PlanUnavailable("当前报告没有可执行的练习卡（目标段/成功标准缺失）。")
    if pp.check_success(snap["before"], snap["success"]) is True:
        raise PlanUnavailable("这个片段按计划标准已经达标，不需要再开始新计划。")
    ts = float(now if now is not None else time.time())
    plan_id = "pp_" + uuid.uuid4().hex[:12]
    con = practice_store.connect()
    try:
        con.execute(
            "UPDATE practice_plan_state SET status='superseded', updated_at=? "
            "WHERE singer_id=? AND reference_id=? AND status='active'",
            (ts, sid, ref))
        con.execute(
            "INSERT INTO practice_plan_state(plan_id,singer_id,reference_id,"
            "baseline_uid,status,plan_json,attempts_json,created_at,updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (plan_id, sid, ref, session_uid, "active",
             json.dumps(snap, ensure_ascii=False), "[]", ts, ts))
        con.commit()
    finally:
        con.close()
    return get_plan(plan_id)


def on_report_saved(report: dict, *, session_uid: str, singer_id: str,
                    reference_id: str | None, created_at: float | None = None) -> int:
    """新报告保存后的自动复测入口；返回评估的计划数。"""
    if not singer_id or not reference_id or not session_uid:
        return 0
    ts = float(created_at if created_at is not None else time.time())
    con = practice_store.connect()
    try:
        rows = con.execute(
            "SELECT * FROM practice_plan_state WHERE singer_id=? AND reference_id=? "
            "AND status='active' AND baseline_uid<>? ORDER BY created_at DESC",
            (singer_id, reference_id, session_uid)).fetchall()
        changed = 0
        for row in rows:
            plan = json.loads(row["plan_json"] or "{}")
            # 只认计划建立之后的新报告；同一报告重算重存不会倒灌。
            if ts < float(plan.get("created_at") or row["created_at"] or 0.0):
                continue
            attempt = pp.evaluate_attempt(plan, report, attempt_uid=session_uid,
                                           created_at=ts)
            try:
                attempts = json.loads(row["attempts_json"] or "[]")
            except (TypeError, ValueError):
                attempts = []
            attempts = [a for a in attempts
                        if isinstance(a, dict) and a.get("session_uid") != session_uid]
            attempts.append(attempt)
            attempts.sort(key=lambda a: a.get("created_at") or 0.0)
            new_status = "passed" if attempt.get("passed") is True else "active"
            con.execute(
                "UPDATE practice_plan_state SET status=?, attempts_json=?, updated_at=? "
                "WHERE plan_id=?",
                (new_status, json.dumps(attempts, ensure_ascii=False), ts, row["plan_id"]))
            changed += 1
        if changed:
            con.commit()
        return changed
    finally:
        con.close()


def status_for_session(session_uid: str, singer_id: str = "",
                       report: dict | None = None) -> dict:
    """当前报告所属歌手/参考的最近有效计划（优先 active，再最近 passed）。"""
    sid, ref, _title = _session_identity(session_uid, singer_id, report)
    if not sid or not ref:
        return {"available": False, "note": "当前报告缺少歌手/参考身份，读不到计划。"}
    con = practice_store.connect()
    try:
        row = con.execute(
            "SELECT * FROM practice_plan_state WHERE singer_id=? AND reference_id=? "
            "AND status IN ('active','passed') "
            "ORDER BY CASE status WHEN 'active' THEN 0 ELSE 1 END, "
            "created_at DESC, rowid DESC LIMIT 1",
            (sid, ref)).fetchone()
    finally:
        con.close()
    if row is None:
        return {"available": False, "note": "这位演唱者在这首歌上还没有 PracticePlan。"}
    plan = _row_to_plan(row)
    plan["is_baseline"] = plan["baseline_uid"] == session_uid
    return {"available": True, "plan": plan}
