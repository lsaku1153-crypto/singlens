from __future__ import annotations

import json
import os

from analysis.agent import executor
from analysis.agent.contracts import ToolContext

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REP = json.load(open(os.path.join(ROOT, "tests", "fixtures", "report_sample.json"),
                     encoding="utf-8"))
CTX = ToolContext(report=REP)


def test_unknown_tool_lists_available():
    out = executor.execute("nope", "{}", CTX)
    assert out["error"]["code"] == "unknown_tool"
    assert "get_phrase" in out["error"]["available"]


def test_invalid_json():
    out = executor.execute("get_phrase", "{bad", CTX)
    assert out["error"]["code"] == "invalid_json"


def test_arguments_must_be_object():
    out = executor.execute("get_phrase", "[1,2]", CTX)
    assert out["error"]["code"] == "invalid_json"


def test_missing_required_arg():
    out = executor.execute("get_phrase", "{}", CTX)
    assert out["error"]["code"] == "invalid_arguments"
    assert "line_no" in out["error"]["message"]
    assert out["error"]["schema"]["properties"]["line_no"]


def test_integer_like_values_are_coerced():
    """`"2"` / `2.0` 是等价的整数写法；很多网关会这么给，不该为此多烧一轮 LLM。"""
    for raw in ('{"line_no":"2"}', '{"line_no":2.0}', '{"line_no":" 2 "}'):
        out = executor.execute("get_phrase", raw, CTX)
        assert out.get("ok") is True, (raw, out)
        assert out["data"]["found"] is True


def test_wrong_type():
    out = executor.execute("get_phrase", '{"line_no":"abc"}', CTX)
    assert out["error"]["code"] == "invalid_arguments"
    assert "整数" in out["error"]["message"]


def test_bool_is_not_an_integer():
    out = executor.execute("get_phrase", '{"line_no":true}', CTX)
    assert out["error"]["code"] == "invalid_arguments"


def test_non_integral_float_is_rejected():
    out = executor.execute("get_phrase", '{"line_no":2.5}', CTX)
    assert out["error"]["code"] == "invalid_arguments"


def test_out_of_range():
    out = executor.execute("get_phrase", '{"line_no":0}', CTX)
    assert out["error"]["code"] == "invalid_arguments"


def test_enum_violation():
    out = executor.execute("list_phrases", '{"order":"middle"}', CTX)
    assert out["error"]["code"] == "invalid_arguments"
    assert "order" in out["error"]["message"]


def test_unknown_argument_rejected():
    out = executor.execute("get_phrase", '{"line_no":2,"style":"pop"}', CTX)
    assert out["error"]["code"] == "invalid_arguments"
    assert "style" in out["error"]["message"]


def test_tool_error_is_structured():
    out = executor.execute("search_lyrics", '{"query":"月"}', CTX)
    assert out["error"]["code"] == "query_too_short"


def test_ok_shape():
    out = executor.execute("get_phrase", '{"line_no":2}', CTX)
    assert out["ok"] is True
    assert out["data"]["found"] is True
    assert isinstance(out["ms"], int) and out["ms"] >= 0


def test_result_is_capped():
    payload = {"items": [{"x": "y" * 100} for _ in range(100)]}
    capped = executor._cap(payload, 512)
    assert capped.get("truncated") is True
    assert len(json.dumps(capped, ensure_ascii=False).encode("utf-8")) <= 512


def test_cap_trims_nested_list_not_just_top_level():
    """大 list 在第二层时也要能砍到，而不是退化成半截 JSON 的 preview。"""
    payload = {"small": [1, 2], "nested": {"rows": [{"x": "y" * 50} for _ in range(200)]}}
    capped = executor._cap(payload, 900)
    assert capped.get("truncated") is True
    assert "preview" not in capped
    assert isinstance(capped["nested"]["rows"], list)
    assert len(json.dumps(capped, ensure_ascii=False).encode("utf-8")) <= 900


def test_cap_keeps_small_payload_intact():
    payload = {"a": 1, "b": [1, 2, 3]}
    assert executor._cap(payload, 4096) == payload
