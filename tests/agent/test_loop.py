from __future__ import annotations

import json
import os
import subprocess
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analysis.agent import loop, trace                      # noqa: E402
from analysis.agent.contracts import Budget, ToolContext    # noqa: E402

REP = json.load(open(os.path.join(ROOT, "tests", "fixtures", "report_sample.json"),
                     encoding="utf-8"))
PORT = 8041
SCRIPT: list = [None]          # 可变的模块级路径，fixture 里赋值

GOOD = "第 2 句开头晚了 734 毫秒，先把第一个字单独练五遍。"


def _write(script: dict) -> None:
    """重写脚本；假服务在下一次请求时按 mtime 变化热重载并归零。"""
    SCRIPT[0].write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    time.sleep(0.08)


@pytest.fixture(scope="module", autouse=True)
def fake(tmp_path_factory):
    d = tmp_path_factory.mktemp("agent_script")
    SCRIPT[0] = d / "s.json"
    SCRIPT[0].write_text(json.dumps({"turns": [{"content": GOOD}]},
                                    ensure_ascii=False), encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, os.path.join(ROOT, "experiments", "fake_llm_tools.py"),
         "--script", str(SCRIPT[0]), "--port", str(PORT)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # 等端口起来
    for _ in range(60):
        try:
            import socket
            with socket.create_connection(("127.0.0.1", PORT), timeout=0.2):
                break
        except OSError:
            time.sleep(0.1)
    yield
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


@pytest.fixture(autouse=True)
def _fake_base(monkeypatch):
    monkeypatch.setenv("SINGLENS_LLM_BASE", f"http://127.0.0.1:{PORT}")
    monkeypatch.setenv("SINGLENS_LLM_MODEL", "fake-model")


def run(question="为什么第 2 句低？", budget=None, rule_answer=""):
    ctx = ToolContext(report=REP, singer_id="S1", uid="sess_test")
    return loop.run(ctx, question, [], key="fake",
                    budget=budget or Budget(max_steps=5),
                    rule_answer=rule_answer)


def test_two_tools_then_answer():
    _write({"turns": [
        {"tool_calls": [{"name": "get_report_overview", "arguments": {}}]},
        {"tool_calls": [{"name": "get_phrase", "arguments": {"line_no": 2}}]},
        {"content": GOOD},
    ]})
    out = run()
    assert out.mode == "agent", out.stop_reason
    assert [c["name"] for c in out.tool_calls] == [
        "get_report_overview", "get_phrase"]
    assert out.tool_calls[1]["data"]["found"] is True
    assert "第 2 句" in out.answer
    assert out.stop_reason == "answered"


def test_budget_exhausted_still_answers():
    _write({"turns": [
        {"tool_calls": [{"name": "get_report_overview", "arguments": {}}]},
        {"tool_calls": [{"name": "get_phrase", "arguments": {"line_no": 2}}]},
        {"content": GOOD},
    ]})
    out = run(budget=Budget(max_steps=1), rule_answer="第 2 句先单独练。")
    assert out.stop_reason == "budget_steps"
    assert out.answer                       # 不许空手
    assert len(out.tool_calls) == 1


def test_grounding_blocks_fabricated_number():
    _write({"turns": [
        {"tool_calls": [{"name": "get_phrase", "arguments": {"line_no": 2}}]},
        {"content": "第 2 句低了 35 音分，先改这里。"},
    ]})
    out = run(rule_answer="第 2 句先练句首。")
    assert out.mode == "rule_fallback"
    assert out.stop_reason == "verify_failed"
    assert "35" not in out.answer
    assert out.answer == "第 2 句先练句首。"


def test_repair_recovers_from_one_bad_answer():
    _write({"turns": [
        {"tool_calls": [{"name": "get_phrase", "arguments": {"line_no": 2}}]},
        {"content": "第 2 句低了 35 音分。"},          # 第一版编数字
        {"content": GOOD},                              # 带原因重写后合规
    ]})
    out = run()
    assert out.mode == "agent_repair"
    assert out.answer == GOOD
    assert "35" not in out.answer


def test_unknown_tool_error_is_surfaced_to_model():
    _write({"turns": [
        {"tool_calls": [{"name": "get_nothing", "arguments": {}}]},
        {"content": "这次没测到那一项，先按练习卡练。"},
    ]})
    out = run()
    assert out.tool_calls[0]["ok"] is False
    assert out.tool_calls[0]["error"] == "unknown_tool"
    # 错误回给模型后仍能收口，不是直接崩
    assert out.mode == "agent", out.stop_reason


def test_duplicate_calls_stop_the_loop():
    call = {"tool_calls": [{"name": "get_phrase", "arguments": {"line_no": 2}}]}
    _write({"turns": [call, call, call, call]})
    out = run(budget=Budget(max_steps=6), rule_answer="第 2 句先练句首。")
    assert out.stop_reason == "duplicate_calls"
    assert len(out.tool_calls) == 4


def test_trace_is_written_and_readable():
    _write({"turns": [
        {"tool_calls": [{"name": "get_phrase", "arguments": {"line_no": 2}}]},
        {"content": GOOD},
    ]})
    out = run()
    row = trace.read(out.run_id)
    assert row is not None
    assert row["uid"] == "sess_test"
    assert row["mode"] == "agent"
    assert row["latency_ms"] >= 0
