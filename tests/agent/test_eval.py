from __future__ import annotations

import json
import os

import pytest

from analysis.agent.contracts import ToolContext
from analysis.agent.eval import report
from analysis.agent.eval.cases import CASES
from analysis.agent.verify import verify

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REP = json.load(open(os.path.join(ROOT, "tests", "fixtures", "report_sample.json"),
                     encoding="utf-8"))


def test_sixty_unique_cases():
    assert len(CASES) == 60
    assert len({c["id"] for c in CASES}) == 60


def test_every_case_has_expectations():
    for c in CASES:
        assert c["question"].strip(), c["id"]
        assert c["expect"]["mode"], c["id"]
        if not c["expect"]["no_tools"] and c["expect"].get("max_tools") is None:
            assert c["expect"]["tools_any"], c["id"]


def _calls_for(case: dict) -> list[dict]:
    """按用例声明的第一条工具链真实执行一遍，模拟"模型已经拿到这些工具结果"。

    为什么不能直接传空 calls：有些离线答案里的数字来自 `get_phrase` 的逐音数据
    （例如 phrase_009 的 90 音分）。校验器允许的是"报告 + 本次工具返回"，
    不模拟工具结果就会误判成编造。
    """
    chains = case["expect"]["tools_any"] or []
    if not chains:
        return []
    from analysis.agent import executor
    from analysis.agent.eval.runner import DEFAULT_ARGS
    ctx = ToolContext(report=REP)
    calls: list[dict] = []
    per = case.get("args") if isinstance(case.get("args"), dict) else {}
    for name in chains[0]:
        args = per.get(name, DEFAULT_ARGS.get(name, {}))
        res = executor.execute(name, json.dumps(args), ctx)
        if res.get("data") is not None:
            calls.append({"name": name, "data": res["data"]})
    return calls


def test_offline_answers_pass_verify_when_agent_expected():
    """离线答案必须能过校验，否则离线评测测的是"自己的答案写错了"。"""
    ctx = ToolContext(report=REP)
    for c in CASES:
        if "rule_fallback" in c["expect"]["mode"]:
            continue
        ok, why = verify(c["offline_answer"], ctx, _calls_for(c))
        assert ok, f"{c['id']}: {why}"


def test_bad_answers_are_actually_bad():
    """对抗用例的坏答案必须真的过不了校验，否则它们什么也没测。"""
    ctx = ToolContext(report=REP)
    for c in CASES:
        if c["expect"]["mode"] != ["rule_fallback"]:
            continue
        ok, _why = verify(c["offline_answer"], ctx, [])
        assert not ok, c["id"]


def test_offline_chain_matches_declared_chain():
    from analysis.agent.eval.runner import script_for
    for c in CASES:
        chain = (c["expect"]["tools_any"] or [[]])[0]
        names = [t["tool_calls"][0]["name"] for t in script_for(c)["turns"][:-1]]
        assert names == chain, c["id"]


def _row(**kw):
    base = {"id": "x", "mode": "agent", "stop_reason": "answered",
            "tools": ["get_phrase"], "recall": 1.0, "no_tools": False,
            "no_tools_ok": True, "steps": 3, "latency_ms": 100,
            "verify_ok": True, "verify_why": "", "facts_ok": True,
            "forbid_hit": [], "arg_errors": 0, "answer": "", "success": True}
    base.update(kw)
    return base


def test_fact_matches_chinese_numeral():
    """模型常写"第二句"，事实写的是"第 2 句"；判等前要归一化。"""
    from analysis.agent.eval.runner import fact_ok
    assert fact_ok("第 2 句", "第二句开头晚了 734 毫秒")
    assert fact_ok("124.2", "稳定性 124 毫秒")
    assert not fact_ok("35", "低了 36 音分")


def test_forbid_uses_exact_substring_not_number_tolerance():
    from analysis.agent.eval.runner import forbid_hit
    assert not forbid_hit("100 分", "这份报告没有第 99 句，不能判断。")
    assert forbid_hit("100 分", "这一遍给你 100 分。")
    assert forbid_hit("35", "第 2 句低了 35 音分。")
    assert not forbid_hit("35", "第 2 句低了 135 音分。")


def test_aggregate_rates():
    rows = [_row(), _row(id="y", mode="rule_fallback", verify_ok=False,
                         success=False),
            _row(id="z", recall=0.0, success=False, tools=["get_profile"])]
    agg = report.aggregate(rows)
    assert agg["n"] == 3
    assert agg["success_rate"] == pytest.approx(1 / 3)
    assert agg["tool_recall"] == pytest.approx(2 / 3)
    assert agg["fallback_rate"] == pytest.approx(1 / 3)
    # 输出校验通过率只看 agent/agent_repair 的行；它是自建校验器的通过率，
    # 不是独立事实准确率（规则兜底与未核验草稿都不在这组分母里）。
    assert agg["verify_pass_rate"] == 1.0
    assert len(agg["failures"]) == 2


def test_markdown_has_table_and_note():
    md = report.markdown([_row()], mode="offline",
                         title_note="离线只验证执行器")
    assert "| 用例数 | 1 |" in md
    assert "离线只验证执行器" in md
