"""把 SingLens 的分析能力暴露为 MCP server（stdio）。

设计
----
· 工具定义**直接复用** `analysis/agent/registry.py` 的 schema，不维护第二份；
· 每个工具多一个 `session_uid` 参数（MCP 没有"当前会话"的概念），
  由本文件注入进 `ToolContext`；
· 只读：不提供改分/写报告的入口；唯一的写方向仍是 `propose_preference`，
  它只返回提案。

SDK 说明：mcp>=2 的低层 API 是 `Server(name, on_list_tools=..., on_call_tool=...)`，
旧版的 `@server.list_tools()` 装饰器已经没有了（2.3.0 实测 AttributeError）。

启动（Claude Desktop / Cursor 的配置里）：

    "command": "<项目>\\.venv\\Scripts\\python.exe",
    "args": ["<项目>\\tools\\mcp_server.py"],
    "env": {"PYTHONPATH": "<项目>"}
"""
from __future__ import annotations

import asyncio
import json
import os
import sys

import mcp.types as types
from mcp.server import Server
from mcp.server.stdio import stdio_server

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from analysis.agent import executor, registry          # noqa: E402
from analysis.agent.contracts import ToolContext        # noqa: E402
from web import agent_services, practice_store          # noqa: E402

SERVER_NAME = "singlens"

_SESSION_PROP = {
    "type": "string",
    "description": "会话 id（先调 list_sessions 取一个）",
}


def _result(payload) -> types.CallToolResult:
    return types.CallToolResult(content=[
        types.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))])


def _error(code: str, message: str) -> types.CallToolResult:
    return _result({"error": {"code": code, "message": message}})


def _schema_with_session(schema: dict) -> dict:
    """在工具自己的 schema 上补 `session_uid`，不动 registry 里的定义。"""
    params = json.loads(json.dumps(schema["function"]["parameters"]))
    props = params.setdefault("properties", {})
    props["session_uid"] = _SESSION_PROP
    required = params.setdefault("required", [])
    if "session_uid" not in required:
        required.insert(0, "session_uid")
    return params


def recent_sessions(limit: int = 10) -> list[dict]:
    """最近的练习会话（跨演唱者）。MCP 客户端先靠它拿 session_uid。"""
    rows: list[dict] = []
    for sid in practice_store.all_singers():
        try:
            for s in practice_store.sessions_of(sid, limit):
                rows.append({
                    "session_uid": s.get("session_uid"),
                    "singer_id": sid,
                    "created_at": s.get("created_at"),
                    "reference_title": s.get("reference_title"),
                    "total": s.get("total"),
                })
        except Exception:  # noqa: BLE001 —— 单个演唱者读失败不影响其它
            continue
    rows.sort(key=lambda r: r.get("created_at") or 0, reverse=True)
    return rows[:max(1, min(50, int(limit)))]


def tool_specs() -> list[types.Tool]:
    tools = [types.Tool(
        name="list_sessions",
        description="列出最近的练习会话，拿到 session_uid 后再调其它工具。",
        inputSchema={
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1,
                                     "maximum": 50, "description": "返回几条"}},
            "required": [],
            "additionalProperties": False,
        })]
    for schema in registry.schemas():
        fn = schema["function"]
        tools.append(types.Tool(
            name=fn["name"], description=fn["description"],
            inputSchema=_schema_with_session(schema)))
    return tools


def dispatch(name: str, arguments: dict | None) -> types.CallToolResult:
    """同步分派，便于单测直接调用（不经过 stdio）。"""
    args = dict(arguments or {})
    if name == "list_sessions":
        return _result(recent_sessions(int(args.get("limit") or 10)))

    if registry.get(name) is None:
        return _error("unknown_tool", f"没有工具 {name}")

    uid = str(args.pop("session_uid", "") or "").strip()
    if not uid:
        return _error("missing_session", "缺 session_uid；先调 list_sessions。")
    rep = practice_store.load_report(uid)
    if not rep:
        return _error("session_not_found", f"没有会话 {uid} 的报告。")

    sid = practice_store.session_owner(uid) or ""
    ctx = ToolContext(report=rep, singer_id=sid, uid=uid,
                      services=agent_services.build(sid, uid, report=rep))
    return _result(executor.execute(name, json.dumps(args, ensure_ascii=False), ctx))


async def on_list_tools(_ctx, _params) -> types.ListToolsResult:
    return types.ListToolsResult(tools=tool_specs())


async def on_call_tool(_ctx, params: types.CallToolRequestParams) -> types.CallToolResult:
    return dispatch(params.name, params.arguments)


server = Server(
    SERVER_NAME,
    version="1.0",
    instructions=("SingLens 的演唱分析工具。先 list_sessions 拿 session_uid，"
                  "再查句级/节拍/练习片段。所有工具只读。"),
    on_list_tools=on_list_tools,
    on_call_tool=on_call_tool,
)


async def _serve() -> None:
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main() -> int:
    asyncio.run(_serve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
