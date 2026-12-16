"""PracticePlan 的纯领域逻辑：快照 → 同段复测 → 达标判定。

这里不依赖 FastAPI、SQLite 或模型：
  · `snapshot_plan` 只把报告里已经可量化的微练习卡固化成一个可持久化计划；
  · `evaluate_attempt` 在新报告的同一参考音段（`from..to`）上按**同一套指标定义**
    重新计算，不信任模型写的分数；
  · `check_success` 是唯一的达标裁定，`None` 表示“没测到”，不是失败/成功。

边界：比较必须由调用方保证是同一歌手、同一 `reference_id` 的新报告。不同参考
（包括为微练习新建的短模板）不做跨参考比较。
"""
from __future__ import annotations

import statistics
import re
import time

SUPPORTED_METRICS = ("pitch_median_abs", "onset_median", "tempo_ratio",
                     "dynamic_range")
SUPPORTED_OPS = ("lte", "gte", "between")
_LABEL_NUM = re.compile(r"第\s*(\d+)(?:\s*[–\-~至]\s*(\d+))?")


def _nums_in(text) -> list[int]:
    out: list[int] = []
    for m in _LABEL_NUM.finditer(str(text or "")):
        for g in m.groups():
            if g is not None and int(g) not in out:
                out.append(int(g))
    return out


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _round(v, n=1):
    return round(float(v), n) if _number(v) else None


def _valid_success(success) -> bool:
    if not isinstance(success, dict) or success.get("metric") not in SUPPORTED_METRICS:
        return False
    op, target = success.get("op"), success.get("target")
    if op == "between":
        return (isinstance(target, (list, tuple)) and len(target) == 2
                and all(_number(x) for x in target)
                and float(target[0]) <= float(target[1]))
    return op in ("lte", "gte") and _number(target)


def check_success(metrics: dict, success: dict) -> bool | None:
    """按计划里预先写好的 op/target 三值判定；缺指标返回 None。"""
    if not isinstance(metrics, dict) or not _valid_success(success):
        return None
    v = metrics.get(success.get("metric"))
    t = success.get("target")
    if not _number(v):
        return None
    v = float(v)
    if success["op"] == "lte":
        return v <= float(t)
    if success["op"] == "gte":
        return v >= float(t)
    return float(t[0]) <= v <= float(t[1])


def segment_metrics(report: dict, r0: int, r1: int) -> dict:
    """取同一参考音段 from..to 的复测指标，口径与 `practice_plan._card_for_span` 一致。

    整遍量（tempo_ratio / dynamic_range / onset_style）本来就不是逐音字段；
    若报告没有提供，则该指标为 None（让 verdict = None，不编造）。
    """
    rep = report or {}
    rows = [s for s in (rep.get("segments") or [])
            if isinstance(s, dict) and isinstance(s.get("ref_note_index"), int)
            and r0 <= s["ref_note_index"] <= r1]
    devs = [abs(float(s["pitch_cents_dev"])) for s in rows
            if _number(s.get("pitch_cents_dev"))]
    onsets = [abs(float(s["onset_dev_ms"])) for s in rows
              if _number(s.get("onset_dev_ms"))]
    out = {
        "notes": len(rows),
        "pitch_median_abs": _round(statistics.median(devs)) if devs else None,
        "pitch_hit_25": (_round(100.0 * sum(d <= 25 for d in devs) / len(devs))
                         if devs else None),
        "pitch_hit_50": (_round(100.0 * sum(d <= 50 for d in devs) / len(devs))
                         if devs else None),
        "onset_median": _round(statistics.median(onsets)) if onsets else None,
        "tempo_ratio": None,
        "dynamic_range": None,
    }
    rh = rep.get("rhythm") or {}
    ex = rep.get("expressiveness") or {}
    if _number(rh.get("tempo_ratio")):
        out["tempo_ratio"] = _round(rh["tempo_ratio"], 3)
    if _number(ex.get("dynamic_range")):
        out["dynamic_range"] = _round(ex["dynamic_range"])
    if _number(ex.get("onset_style")):
        out["onset_median"] = _round(ex["onset_style"])
    return out


def snapshot_plan(report: dict, *, baseline_uid: str, singer_id: str,
                  reference_id: str, reference_title: str = "",
                  now: float | None = None) -> dict | None:
    """从报告的快照创建计划正文；缺可量化成功标准/目标段/参考身份就返回 None。"""
    rep = report or {}
    card = rep.get("practice_card")
    if not isinstance(card, dict) or card.get("available") is False:
        return None
    if not reference_id:
        return None
    success = card.get("success")
    if not _valid_success(success):
        return None
    seg = card.get("segment") if isinstance(card.get("segment"), dict) else {}
    r0, r1 = seg.get("from"), seg.get("to")
    if (not isinstance(r0, int) or not isinstance(r1, int)
            or isinstance(r0, bool) or isinstance(r1, bool)
            or r0 < 0 or r1 < r0):
        return None
    before = card.get("before") if isinstance(card.get("before"), dict) else None
    if before is None:
        before = segment_metrics(rep, r0, r1)
    if not _number(before.get(success["metric"])):
        return None
    action = card.get("action")
    if not action:
        steps = card.get("steps") if isinstance(card.get("steps"), list) else []
        action = steps[0] if steps and isinstance(steps[0], str) else (
            card.get("focus") or "按报告里指出的这一小段慢速练一遍，再重唱同一首。")
    ctx = card.get("context") if isinstance(card.get("context"), dict) else {}
    label = card.get("label") or card.get("focus") or f"第 {r0 + 1}–{r1 + 1} 个音"
    target = {
        "kind": card.get("kind") or "",
        "label": label,
        "label_numbers": _nums_in(label),
        "line_no": ctx.get("line_no"),
        "time": ctx.get("time"),
        "from": r0, "to": r1,
        "start_ms": seg.get("start_ms"), "end_ms": seg.get("end_ms"),
    }
    return {
        "schema": 1,
        "baseline_uid": baseline_uid,
        "singer_id": singer_id,
        "reference_id": reference_id,
        "reference_title": reference_title or (rep.get("meta") or {}).get("reference_title") or "",
        "target": target,
        "action": action,
        "success": {
            "metric": success["metric"], "op": success["op"],
            "target": success["target"], "unit": success.get("unit") or "",
            "label": success.get("label") or card.get("done") or "",
        },
        "before": before,
        "created_at": float(now if now is not None else time.time()),
    }


def evaluate_attempt(plan: dict, report: dict, *, attempt_uid: str,
                     created_at: float | None = None) -> dict:
    """在新报告上测同一段；passed 三值：True/False/None。"""
    target = plan.get("target") or {}
    success = plan.get("success") or {}
    r0, r1 = int(target.get("from", 0)), int(target.get("to", -1))
    after = segment_metrics(report or {}, r0, r1)
    before = plan.get("before") or {}
    changes = {}
    for metric in SUPPORTED_METRICS:
        b, a = before.get(metric), after.get(metric)
        if _number(b) and _number(a):
            changes[metric] = {"before": _round(b), "after": _round(a),
                               "delta": _round(float(a) - float(b))}
    return {
        "session_uid": attempt_uid,
        "created_at": float(created_at if created_at is not None else time.time()),
        "metrics": after,
        "passed": check_success(after, success),
        "changes": changes,
    }


def next_action(status: str, attempts: list[dict]) -> str:
    """给 Agent/界面的确定性下一步提示；不是模型生成的新分数。"""
    if status == "passed":
        return "已达标：回到最新报告查看整体变化，再让用户确认下一步。"
    if status == "superseded":
        return "这个计划已被新计划替代，不再用作当前目标。"
    if not attempts:
        return "按计划练一遍，再用同一首参考完整重唱；新报告保存后会自动判定。"
    last = attempts[-1]
    if last.get("passed") is None:
        return "这次没测到目标片段：先确认唱完整、对齐可信，再用同一首参考重唱。"
    if len(attempts) == 1:
        return "还没达标：按同一个动作再练一遍，再用同一首参考重唱。"
    return "连续两次未达标：建议缩小片段或放慢速度，和用户确认后再定新计划。"
