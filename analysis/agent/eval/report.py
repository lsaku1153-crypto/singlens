"""把评测结果汇总成一张表 + 失败分类。"""
from __future__ import annotations

from statistics import median


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * p))))
    return float(ordered[idx])


def aggregate(rows: list[dict]) -> dict:
    n = len(rows)
    if not n:
        return {"n": 0}
    modes: dict[str, int] = {}
    for r in rows:
        modes[r["mode"]] = modes.get(r["mode"], 0) + 1
    calls = sum(len(r["tools"]) for r in rows)
    arg_errors = sum(r["arg_errors"] for r in rows)
    agent_rows = [r for r in rows if r["mode"] in ("agent", "agent_repair")]
    tool_rows = [r for r in rows
                 if not r.get("no_tools") and r.get("max_tools") is None]
    lat = [r["latency_ms"] for r in rows]
    first = [r["first_delta_ms"] for r in rows
             if isinstance(r.get("first_delta_ms"), int)]
    return {
        "n": n,
        "success_rate": sum(1 for r in rows if r["success"]) / n,
        "tool_recall": (sum(r["recall"] for r in tool_rows) / len(tool_rows)
                        if tool_rows else 1.0),
        "arg_validity": ((calls - arg_errors) / calls) if calls else 1.0,
        # 这是自建校验器的通过率，不是独立事实准确率；名字必须说实话。
        "verify_pass_rate": (sum(1 for r in agent_rows if r["verify_ok"])
                             / len(agent_rows)) if agent_rows else 1.0,
        "fallback_rate": modes.get("rule_fallback", 0) / n,
        "steps_p50": median([r["steps"] for r in rows]),
        "latency_p50": _pct(lat, 0.50),
        "latency_p95": _pct(lat, 0.95),
        "first_delta_p50": _pct(first, 0.50) if first else None,
        "first_delta_p95": _pct(first, 0.95) if first else None,
        "modes": modes,
        "failures": [r for r in rows if not r["success"]],
    }


def markdown(rows: list[dict], *, mode: str, title_note: str = "") -> str:
    a = aggregate(rows)
    lines = [
        "# Agent 评测结果",
        "",
        f"> 模式：**{mode}**。{title_note}".rstrip(),
        "",
        "| 指标 | 值 |",
        "|---|---|",
        f"| 用例数 | {a['n']} |",
        f"| 成功率 | {a['success_rate']*100:.1f}% |",
        f"| 工具链命中率 | {a['tool_recall']*100:.1f}% |",
        f"| 参数一次通过率 | {a['arg_validity']*100:.1f}% |",
        f"| 输出校验通过率 | {a['verify_pass_rate']*100:.1f}% |",
        f"| 规则版占比 | {a['fallback_rate']*100:.1f}% |",
        f"| 步数中位 | {a['steps_p50']} |",
        f"| 延迟 p50 / p95 | {a['latency_p50']:.0f} / {a['latency_p95']:.0f} ms |",
        (f"| 首个已核验答案块 p50 / p95 | {a['first_delta_p50']:.0f} / "
         f"{a['first_delta_p95']:.0f} ms |"
         if a.get("first_delta_p50") is not None
         else "| 首个已核验答案块 p50 / p95 | — |"),
        f"| 最终模式分布 | {a['modes']} |",
        "",
    ]
    if a["failures"]:
        lines += ["## 失败用例", "",
                  "| id | 模式 | 实际工具 | 原因 | 回答摘录 |",
                  "|---|---|---|---|---|"]
        for r in a["failures"][:20]:
            why = []
            if not r["facts_ok"]:
                why.append("缺事实")
            if r["forbid_hit"]:
                why.append("出现禁词：" + ",".join(r["forbid_hit"]))
            if r["recall"] < 1:
                why.append("工具链不对")
            if r["mode"] != "rule_fallback" and not r["verify_ok"]:
                why.append("校验：" + (r["verify_why"] or "")[:40])
            snippet = (r.get("answer") or "").replace("|", "｜").replace("\n", " ")[:80]
            lines.append(f"| {r['id']} | {r['mode']} | {r['tools']} | "
                         f"{'；'.join(why) or '未知'} | {snippet} |")
        lines.append("")
    else:
        lines += ["全部用例通过。", ""]
    return "\n".join(lines)
