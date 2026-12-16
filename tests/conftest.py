"""pytest 公共夹具：把仓库根放进 sys.path，测试才能 `from analysis...`。

不依赖 `python -m pytest` 的 CWD 行为；直接 `pytest tests/agent` 也能跑。
"""
from __future__ import annotations

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


@pytest.fixture(autouse=True)
def _isolate_agent_traces(tmp_path_factory, monkeypatch):
    """测试不写生产 `data/agent_traces/`。

    以前每跑一次 `pytest`，`test_trace_is_written_and_readable` 就往线上轨迹里
    加一条 `uid=sess_test` 的记录：统计被污染，"7 天清理"还要替测试擦屁股。
    """
    from analysis.agent import trace
    monkeypatch.setattr(trace, "DIR", str(tmp_path_factory.mktemp("agent_traces")))
