"""Agent vs 单次大 prompt 的 A/B 对照。

两边用同一批用例、同一份报告、同一个模型、同样的输出约束；
唯一差别：Agent 可以调 9 个只读工具分次取证据，对照组一次拿到整份报告。

判定口径两边统一成三项：verify 通过 + 事实命中 + 禁词未触发。
（Agent 侧的 success 还包含 tools_ok / mode_ok，那是 Agent 专有指标，不参与对比。）

    .venv\\Scripts\\python.exe experiments/_agent_ab.py --mode live --limit 3
    .venv\\Scripts\\python.exe experiments/_agent_ab.py --mode live
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from analysis import coach                                          # noqa: E402
from analysis.agent import client                                   # noqa: E402
from analysis.agent.contracts import ToolContext                    # noqa: E402
from analysis.agent.eval import runner                              # noqa: E402
from analysis.agent.eval.cases import CASES                         # noqa: E402
from analysis.agent.verify import strip_denials, verify             # noqa: E402
from analysis.persona import system_header                          # noqa: E402

# 与 Agent 同一套人格与行为约束，只删掉「你有工具 / 先调 overview」这类指令。
SINGLE_SYSTEM = system_header("report") + """

输出要求：
1. 用 2–4 段自然中文回答，像教练当面说话。
2. 回答里出现的数字、句号、时间，必须来自下面这份报告；不要自己换算或外推。
3. 最多引用 3 个数字；先回应人，再说一个最该改的点，最后给一个马上能做的动作。
4. 不重新评分、不承诺结果、不诊断声带。
只输出回答正文，不要 markdown 代码块。"""


def _pct(n: int, d: int) -> float:
    return round(100.0 * n / d, 1) if d else 0.0


def _p50(xs):
    return statistics.median(xs) if xs else 0


def _p95(xs):
    if not xs:
        return 0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(len(xs) * 0.95))]


def run_single(case: dict, rep: dict, key: str) -> dict:
    ctx = ToolContext(report=rep, uid="ab")
    msgs = [
        {"role": "system", "content": SINGLE_SYSTEM},
        {"role": "user", "content":
            "报告（JSON）：\n" + json.dumps(rep, ensure_ascii=False)
            + "\n\n学生的问题：" + case["question"]},
    ]
    t0 = time.time()
    ans, usage = "", {}
    try:
        resp = client.chat(msgs, tools=None, max_tokens=1200,
                           timeout=30.0, key=key, retries=0)
        usage = resp.get("usage") or {}
        ans = ((resp.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        ans = ans.strip()
    except Exception as e:  # noqa: BLE001
        ans = ""
        usage = {"error": str(e)[:120]}

    exp = case["expect"]
    # 对照臂把整份报告都放进了 user prompt，因此它看到的证据就是整份报告。
    # 2026-12-16 起 verify 只认 calls 里的工具返回；这里显式用一份 pseudo-call
    # 把“整份报告”作为基线已读证据交给校验器，保持两臂校验口径公平。
    baseline_evidence = [{"name": "full_report_baseline", "data": rep}]
    ok, why = verify(ans, ctx, baseline_evidence)
    facts_ok = all(runner.fact_ok(f, ans) for f in exp["facts"])
    forbid = [f for f in exp["forbid"] if runner.forbid_hit(f, strip_denials(ans))]
    return {
        "id": case["id"], "arm": "single",
        "verify_ok": ok, "verify_why": why,
        "facts_ok": facts_ok, "forbid": forbid,
        "prompt_tokens": usage.get("prompt_tokens") or 0,
        "completion_tokens": usage.get("completion_tokens") or 0,
        "latency_ms": int((time.time() - t0) * 1000),
        "answer": ans[:300],
    }


def run_agent(case: dict, key: str, rep: dict) -> dict:
    row = runner.run_case(case, key=key, report=rep)
    return {
        "id": case["id"], "arm": "agent",
        "verify_ok": row["verify_ok"], "verify_why": row["verify_why"],
        "facts_ok": row["facts_ok"], "forbid": row["forbid_hit"],
        "prompt_tokens": 0,          # Agent 侧是多轮累加，见 trace 里的 usage
        "completion_tokens": 0,
        "latency_ms": row["latency_ms"],
        "answer": row["answer"],
        "tools": row["tools"], "mode": row["mode"],
    }


def summarize(rows: list[dict]) -> dict:
    n = len(rows)
    lat = [r["latency_ms"] for r in rows if r["latency_ms"]]
    return {
        "n": n,
        "verify": _pct(sum(1 for r in rows if r["verify_ok"]), n),
        "facts": _pct(sum(1 for r in rows if r["facts_ok"]), n),
        "forbid": sum(1 for r in rows if r["forbid"]),
        "all_ok": _pct(sum(1 for r in rows
                           if r["verify_ok"] and r["facts_ok"] and not r["forbid"]), n),
        "lat_p50": _p50(lat), "lat_p95": _p95(lat),
        "prompt_tokens_p50": _p50([r["prompt_tokens"] for r in rows
                                   if r["prompt_tokens"]]),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["live"], default="live")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default=os.path.join(ROOT, "docs", "AGENT_AB.md"))
    a = ap.parse_args()

    key = coach.load_key() or ""
    if not key:
        print("没有 API key。")
        return 2

    cases = [c for c in CASES if not c["offline_only"]]
    if a.limit:
        cases = cases[:a.limit]
    rep = runner.load_report()

    single, agent = [], []
    t0 = time.time()
    for i, case in enumerate(cases, 1):
        s = run_single(case, rep, key)
        g = run_agent(case, key, rep)
        single.append(s)
        agent.append(g)
        print(f"  [{i:02d}/{len(cases)}] {case['id']:<18} "
              f"single={'ok' if s['verify_ok'] and s['facts_ok'] and not s['forbid'] else 'FAIL':<4} "
              f"agent={'ok' if g['verify_ok'] and g['facts_ok'] and not g['forbid'] else 'FAIL'}",
              flush=True)

    ss, sa = summarize(single), summarize(agent)
    md = [
        "# Agent vs 单次大 prompt",
        "",
        "> live 模式，真实模型；两边同用例、同报告、同模型、同 temperature。",
        "",
        "| 指标 | 单次大 prompt | Agent |",
        "|---|---|---|",
        f"| 用例数 | {ss['n']} | {sa['n']} |",
        f"| verify 通过率 | {ss['verify']}% | {sa['verify']}% |",
        f"| 事实命中率 | {ss['facts']}% | {sa['facts']}% |",
        f"| 禁词命中次数 | {ss['forbid']} | {sa['forbid']} |",
        f"| 三项全过 | {ss['all_ok']}% | {sa['all_ok']}% |",
        f"| 延迟 p50 / p95 | {ss['lat_p50']} / {ss['lat_p95']} ms | "
        f"{sa['lat_p50']} / {sa['lat_p95']} ms |",
        f"| prompt tokens p50 | {ss['prompt_tokens_p50']} | 多轮累加，见 trace |",
        "",
    ]
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("\n".join(md))
        f.write(f"\n\n> 用时 {time.time() - t0:.1f}s，生成于 "
                f"{time.strftime('%Y-%m-%d %H:%M')}。\n")

    print()
    print(f"  单次大 prompt：verify {ss['verify']}%  事实 {ss['facts']}%  "
          f"三项全过 {ss['all_ok']}%  延迟 p50 {ss['lat_p50']}ms")
    print(f"  Agent        ：verify {sa['verify']}%  事实 {sa['facts']}%  "
          f"三项全过 {sa['all_ok']}%  延迟 p50 {sa['lat_p50']}ms")
    print(f"  报告：{a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
