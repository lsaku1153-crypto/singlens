from __future__ import annotations

import json

from tools import mcp_server


def _payload(result) -> dict:
    return json.loads(result.content[0].text)


def test_tool_specs_include_session_uid():
    tools = mcp_server.tool_specs()
    names = [t.name for t in tools]
    assert len(names) == 12          # 11 个分析/计划工具 + list_sessions
    assert "list_sessions" in names
    spec = next(t for t in tools if t.name == "get_phrase")
    props = spec.input_schema["properties"]
    assert "session_uid" in props
    assert "session_uid" in spec.input_schema["required"]


def test_unknown_tool_is_structured():
    out = _payload(mcp_server.dispatch("nope", {}))
    assert out["error"]["code"] == "unknown_tool"


def test_missing_session_is_structured():
    out = _payload(mcp_server.dispatch("get_phrase", {"line_no": 2}))
    assert out["error"]["code"] == "missing_session"


def test_missing_report_is_structured():
    out = _payload(mcp_server.dispatch("get_phrase",
                                       {"session_uid": "sess_not_exist",
                                        "line_no": 2}))
    assert out["error"]["code"] == "session_not_found"


def test_list_sessions_returns_list():
    body = _payload(mcp_server.dispatch("list_sessions", {"limit": 3}))
    assert isinstance(body, list)
    assert len(body) <= 3
