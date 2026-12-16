"""PracticePlan 工具：只读查看计划状态；生成一个待确认的计划提案。

真正的落库/复测在 web 层的计划服务（由 ToolContext.services 注入）：
  · `practice_plan_proposal(singer_id)` → 从当前报告卡生成不落库提案；
  · `practice_plan_status(singer_id)` → 该歌手/参考最近一次 active/passed 计划。
工具层只做参数/异常收敛，不计算分数，也不绕过用户确认。
"""
from __future__ import annotations

from analysis.agent.contracts import ToolContext
from analysis.agent.registry import tool


@tool(
    "propose_practice_plan",
    "当用户明确说‘给我定下一遍练习计划 / 开始一个练习计划 / 按计划练’时调用。"
    "它从当前报告里已量化的练习卡生成一份提案（目标段、当前值、成功标准、一个动作）；"
    "**只提议，不落库**，必须用户确认才开始。用户只是问普通建议时不要调用。",
)
def propose_practice_plan(ctx: ToolContext) -> dict:
    fn = (ctx.services or {}).get("practice_plan_proposal")
    if not callable(fn):
        return {"available": False, "saved": False, "note": "没有 PracticePlan 服务。"}
    try:
        res = fn(ctx.singer_id) or {}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "saved": False,
                "note": f"读取练习计划提案失败：{str(e)[:60]}"}
    if not isinstance(res, dict):
        return {"available": False, "saved": False, "note": "计划服务没有返回可用提案。"}
    return res


@tool(
    "get_practice_plan_status",
    "查看当前演唱者/同一参考曲目最近的 PracticePlan 状态：目标、基线、每次复测的"
    "before/after、是否达标、尝试次数和确定性 next_action。用户问‘上次计划怎么样/"
    "过了吗/下一步练什么’或新报告已自动复测时先调用；不要用报告总分替代这一判定。",
)
def get_practice_plan_status(ctx: ToolContext) -> dict:
    fn = (ctx.services or {}).get("practice_plan_status")
    if not callable(fn):
        return {"available": False, "note": "没有 PracticePlan 状态服务。"}
    try:
        res = fn(ctx.singer_id) or {}
    except Exception as e:  # noqa: BLE001
        return {"available": False, "note": f"读取练习计划状态失败：{str(e)[:60]}"}
    if not isinstance(res, dict):
        return {"available": False, "note": "计划服务没有返回可用状态。"}
    return res
