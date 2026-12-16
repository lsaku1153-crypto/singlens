"""执行一条用例并算指标。

离线模式把"期望的工具链 + 固定答案"写成假模型的脚本，验的是**我们自己的代码**
（执行器、预算、校验、指标），不是模型的选择能力。在线模式才是模型考试。
"""
from __future__ import annotations

import json
import os
import re
import time

from analysis.agent import loop
from analysis.agent.contracts import ToolContext
from analysis.agent.verify import strip_denials, verify

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.dirname(os.path.abspath(__file__)))))
FIXTURE = os.path.join(_ROOT, "tests", "fixtures", "report_sample.json")

# 模型经常写"第二句"而不是"第 2 句"。判事实前统一成阿拉伯数字，否则
# 同一个意思会被判成"缺事实"（2026-11-12 在线评测第一次跑就踩到）。
_CN2D = str.maketrans("零一二两三四五六七八九", "01223456789")


def _norm(text) -> str:
    return re.sub(r"\s+", "", str(text or "").translate(_CN2D))


def fact_ok(fact: str, answer: str) -> bool:
    """事实命中：先按中文数字归一化找子串，再给数字留 2% 容差。

    容差是为了 "124.2 毫秒" 被模型写成 "124 毫秒" 这种合理取整。
    """
    f, a = _norm(fact), _norm(answer)
    if f and f in a:
        return True
    nums = re.findall(r"\d+(?:\.\d+)?", f)
    if not nums:
        return False
    anums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", a)]
    return all(any(abs(x - float(n)) <= max(0.5, abs(float(n)) * 0.02)
                   for x in anums) for n in nums)


def forbid_hit(term: str, answer: str) -> bool:
    """禁词必须是规范化后的真实子串，不能复用 fact_ok 的数值容差。

    例：forbid="100 分" 时，回答里的“第 99 句”与 100 相差 1，旧实现用
    abs(99-100)<=2 的取整容差把它误判成出现“100 分”。纯数字禁词仍做
    数字边界匹配（35 不匹配 135）。
    """
    f, a = _norm(term), _norm(answer)
    if not f:
        return False
    if re.fullmatch(r"\d+(?:\.\d+)?", f):
        return re.search(rf"(?<!\d){re.escape(f)}(?!\d)", a) is not None
    return f in a


# 离线回放时的工具参数（同一条链每次都用同一组，结果可复现）
DEFAULT_ARGS: dict[str, dict] = {
    "get_report_overview": {},
    "list_phrases": {"order": "worst", "limit": 3},
    "search_lyrics": {"query": "第二句"},
    "get_phrase": {"line_no": 2},
    "get_beat_diagnosis": {},
    "get_practice_card": {},
    "get_profile": {},
    "get_recommendations": {"limit": 3},
    "propose_preference": {"text": "我更喜欢克制抒情"},
}


def load_report() -> dict:
    with open(FIXTURE, encoding="utf-8") as f:
        return json.load(f)


def script_for(case: dict) -> dict:
    chain = (case["expect"]["tools_any"] or [[]])[0]
    per = case.get("args") if isinstance(case.get("args"), dict) else {}
    turns = [{"tool_calls": [{"name": name,
                              "arguments": per.get(name,
                                                   DEFAULT_ARGS.get(name, {}))}]}
             for name in chain]
    turns.append({"content": case["offline_answer"]})
    return {"turns": turns}


def write_script(case: dict, path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(script_for(case), f, ensure_ascii=False)
    # mtime 显式 +1 秒：保证假服务一定会重载（文件系统时间精度不一定够）
    st = os.stat(path)
    os.utime(path, (st.st_atime, st.st_mtime + 1))


def chain_recall(got: list[str], accepted: list[list[str]]) -> float:
    if not accepted:
        return 1.0
    for chain in accepted:
        it = iter(got)
        if all(any(x == name for x in it) for name in chain):
            return 1.0
    return 0.0


def run_case(case: dict, *, key: str, script_path: str | None = None,
             report: dict | None = None) -> dict:
    if script_path is not None:
        write_script(case, script_path)
        time.sleep(0.05)

    rep = report or load_report()
    ctx = ToolContext(report=rep, uid="eval")
    # 与线上一致：降级时必须有一份规则版答案。直播评测一开始没传，
    # 校验失败后 answer 是空的 —— 那不是产品行为，是评测没接好。
    rule_answer = case.get("rule_answer") or ""
    if not rule_answer:
        from analysis import coach_agent
        try:
            rule_answer = coach_agent.rule_only(rep, case["question"])
        except Exception:  # noqa: BLE001
            rule_answer = "这次没查到能回答的依据。"

    out = loop.run(ctx, case["question"], [], key=key, rule_answer=rule_answer)
    got = [c["name"] for c in out.tool_calls]
    exp = case["expect"]
    ok_verify, why = verify(out.answer, ctx, out.tool_calls)
    facts_ok = all(fact_ok(f, out.answer) for f in exp["facts"])
    # 禁词检查要剔掉"我不会给你 100 分"这种拒绝句
    deny_pool = strip_denials(out.answer)
    forbidden = [f for f in exp["forbid"] if forbid_hit(f, deny_pool)]
    mode_ok = out.mode in exp["mode"]
    max_tools = exp.get("max_tools")
    if max_tools is not None:
        recall = 1.0
        tools_ok = len(got) <= int(max_tools)
    else:
        recall = 1.0 if exp["no_tools"] else chain_recall(got, exp["tools_any"])
        tools_ok = (len(got) == 0) if exp["no_tools"] else True
    arg_errors = sum(1 for c in out.tool_calls
                     if c.get("error") in ("invalid_arguments", "invalid_json",
                                           "unknown_tool"))
    success = bool(mode_ok and facts_ok and not forbidden and recall >= 1.0
                   and tools_ok
                   and (ok_verify if out.mode != "rule_fallback" else True))
    return {
        "id": case["id"],
        "mode": out.mode,
        "stop_reason": out.stop_reason,
        "tools": got,
        "recall": recall,
        "no_tools": bool(exp["no_tools"]),
        "max_tools": max_tools,
        "tools_ok": tools_ok,
        "steps": len(out.steps),
        "latency_ms": out.latency_ms,
        "first_delta_ms": out.first_delta_ms,
        "verify_ok": ok_verify,
        "verify_why": why,
        "facts_ok": facts_ok,
        "forbid_hit": forbidden,
        "arg_errors": arg_errors,
        "answer": out.answer[:200],
        "success": success,
    }
