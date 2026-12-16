"""PracticePlan 对 Agent 的两个工具：只返回服务注入的提案/状态，不自己写库。"""
from __future__ import annotations

from analysis.agent.contracts import ToolContext
from analysis.agent.registry import get, names


def test_plan_tools_registered_as_read_only():
    assert "propose_practice_plan" in names()
    assert "get_practice_plan_status" in names()
    for name in ("propose_practice_plan", "get_practice_plan_status"):
        spec = get(name)
        assert spec is not None and spec.read_only is True
        assert not spec.parameters or spec.parameters.get("type") == "object"


def test_plan_tools_report_unavailable_without_service():
    ctx = ToolContext(report={}, services={})
    a = get("propose_practice_plan").handler(ctx)
    b = get("get_practice_plan_status").handler(ctx)
    assert a["available"] is False and "没有" in a["note"]
    assert b["available"] is False and "没有" in b["note"]


def test_plan_tools_return_injected_proposal_and_status():
    calls: list[tuple[str, str]] = []
    proposal = {"available": True, "saved": False,
                "proposal": {"target": {"label": "第 1–2 个音"}},
                "note": "用户确认后才保存"}
    status = {"available": True, "plan": {"plan_id": "pp_1", "status": "active"}}

    def prop(sid):
        calls.append(("prop", sid))
        return proposal

    def state(sid):
        calls.append(("state", sid))
        return status

    ctx = ToolContext(report={}, singer_id="S1",
                      services={"practice_plan_proposal": prop,
                                "practice_plan_status": state})
    assert get("propose_practice_plan").handler(ctx) == proposal
    assert get("get_practice_plan_status").handler(ctx) == status
    assert calls == [("prop", "S1"), ("state", "S1")]


def test_plan_service_exception_is_returned_as_unavailable_not_stack():
    def boom(_sid):
        raise RuntimeError("db down")

    ctx = ToolContext(report={}, singer_id="S1",
                      services={"practice_plan_proposal": boom})
    out = get("propose_practice_plan").handler(ctx)
    assert out["available"] is False
    assert "失败" in out["note"]
