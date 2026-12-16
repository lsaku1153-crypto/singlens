"""真实歌曲 holdout 的结构自检（不跑模型）。

这里不验"模型答得对不对"——那是 `_agent_eval.py --suite holdout --mode live`
的事；这里只保证：报告形状、10 条用例、期望值都能在 fixture 里对上，
避免 holdout 自己写错事实。
"""
from __future__ import annotations

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from analysis.agent import registry, verify                      # noqa: E402
from analysis.agent.contracts import ToolContext                 # noqa: E402
from analysis.agent.eval import holdout                          # noqa: E402

REP = holdout.load_report()
CTX = ToolContext(report=REP, uid="holdout")
CASES = holdout.CASES


def test_ten_unique_cases():
    assert len(CASES) == 10
    assert len({c["id"] for c in CASES}) == 10
    assert all(c["id"].startswith("holdout_") for c in CASES)


def test_fixture_is_real_song_shape_but_anonymized():
    phrases = ((REP.get("rhythm") or {}).get("phrase") or {}).get("phrases") or []
    assert len(phrases) == 43
    assert all("测试歌词" in (p.get("text") or "") for p in phrases)
    assert REP["meta"]["reference_source"] == "song_vocal"
    assert REP["meta"]["reference_lyrics_count"] == 45
    assert REP["practice_card"]["available"] is True
    card = registry.get("get_practice_card").handler(CTX)
    assert card["label_numbers"] == [15, 17]
    # 不许把原歌词带进来
    blob = json.dumps(REP, ensure_ascii=False)
    for word in ("你始终", "是否对", "原本给", "过火", "张信哲"):
        assert word not in blob, word


def test_expected_tool_chains_exist():
    for case in CASES:
        for chain in case["expect"]["tools_any"]:
            for name in chain:
                assert registry.get(name) is not None, (case["id"], name)


def test_expected_facts_are_verifiable():
    """把"模型可能会说的话"写成离线答案，确认校验器会放行。

    覆盖 5 类期望事实：分数、句号、歌词句、节拍、问题片段。
    """
    samples = {
        "holdout_overview": "这次总评 75.9，音准 80.7，节奏 64.7。",
        "holdout_worst": "最差的是第 3 句，00:35 开始。",
        "holdout_phrase": "第 3 句进唱早了 1306 毫秒，句长是参考的 1.415 倍。",
        "holdout_lyrics": "找到了第 7 句，00:51 开始。",
        "holdout_beat": "踩中率 55.9%，最不稳的是 04:11。",
        "holdout_problems": "第 18–20 个音这段偏高，中位 160 音分。",
        "holdout_best": "第 22 句最好，97.8 分。",
        "holdout_missing": "这一遍没有第 99 句，查不到，不能判断。",
    }
    def evidence(name, **args):
        data = registry.get(name).handler(CTX, **args)
        return {"name": name, "data": data}

    calls = {
        "holdout_overview": [evidence("get_report_overview")],
        "holdout_worst": [evidence("list_phrases", order="worst")],
        "holdout_phrase": [evidence("get_phrase", line_no=3)],
        "holdout_lyrics": [evidence("get_phrase", line_no=7)],
        "holdout_beat": [evidence("get_beat_diagnosis")],
        "holdout_problems": [evidence("get_report_overview")],
        "holdout_best": [evidence("list_phrases", order="best")],
        "holdout_missing": [evidence("get_phrase", line_no=99)],
    }
    for cid, answer in samples.items():
        ok, why = verify.verify(answer, CTX, calls[cid])
        assert ok, (cid, why)
