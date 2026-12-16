"""Agent 评测入口。

    .venv\\Scripts\\python.exe experiments/_agent_eval.py --mode offline
    .venv\\Scripts\\python.exe experiments/_agent_eval.py --mode live --limit 20

离线模式用假模型回放"期望工具链 + 固定答案"，**只验证执行器、预算、校验器和指标**，
不证明模型会自己选对工具；真正的模型成绩必须跑 `--mode live`。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from analysis import coach                                  # noqa: E402
from analysis.agent.eval import report, runner               # noqa: E402
from analysis.agent.eval.cases import CASES                 # noqa: E402

PY = os.path.join(ROOT, ".venv", "Scripts", "python.exe")
PORT_LLM = 8070
SCRIPT = os.path.join(ROOT, "data", "agent_traces", "_eval_script.json")
OUT = os.path.join(ROOT, "docs", "AGENT_EVAL.md")
HOLDOUT_OUT = os.path.join(ROOT, "docs", "AGENT_EVAL_HOLDOUT.md")


def start_fake() -> subprocess.Popen:
    os.makedirs(os.path.dirname(SCRIPT), exist_ok=True)
    with open(SCRIPT, "w", encoding="utf-8") as f:
        json.dump({"turns": [{"content": "占位"}]}, f, ensure_ascii=False)
    proc = subprocess.Popen(
        [PY, os.path.join(ROOT, "experiments", "fake_llm_tools.py"),
         "--script", SCRIPT, "--port", str(PORT_LLM)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        try:
            import socket
            with socket.create_connection(("127.0.0.1", PORT_LLM), timeout=0.2):
                return proc
        except OSError:
            time.sleep(0.1)
    proc.terminate()
    raise RuntimeError("假模型没起来")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["offline", "live"], default="offline")
    ap.add_argument("--suite", choices=["golden", "holdout"], default="golden",
                    help="golden=60 条固定集；holdout=真实歌曲 10 条（只跑 live）")
    ap.add_argument("--limit", type=int, default=0)
    # 默认输出按模式分开：离线报告是 CI 产物，不能覆盖线上那份 live 报告。
    # （2026-11-12 踩过：`_run_all.py` 跑完离线评测，把 AGENT_EVAL.md 的
    #   96.4% 覆盖成了 60/60 的离线数字。）
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    if a.suite == "holdout" and a.mode == "offline":
        print("holdout 只跑 live：它没有离线固定答案。")
        return 2
    if not a.out:
        if a.suite == "holdout":
            a.out = HOLDOUT_OUT
        else:
            a.out = (OUT if a.mode == "live"
                     else os.path.join(ROOT, "data", "agent_traces",
                                       "_agent_eval_offline.md"))

    if a.suite == "holdout":
        from analysis.agent.eval import holdout as holdout_mod
        cases = holdout_mod.CASES
        report_obj = holdout_mod.load_report()
        note = "真实歌曲 holdout（10 条；歌词文本已匿名化，数字/时序/句级分数保留）。"
    else:
        cases = CASES
        report_obj = None
        note = ""
    cases = cases[:a.limit] if a.limit else cases
    fake = None
    if a.mode == "offline":
        fake = start_fake()
        os.environ["SINGLENS_LLM_BASE"] = f"http://127.0.0.1:{PORT_LLM}"
        os.environ["SINGLENS_LLM_MODEL"] = "fake-model"
        key = "fake"
        note = ("离线只验证执行器/预算/校验/指标，**不证明模型的工具选择能力**；"
                "这一栏的数字不能当简历指标。")
        script_path = SCRIPT
    else:
        cases = [c for c in cases if not c["offline_only"]]
        key = coach.load_key() or ""
        if not key:
            print("没有 API key：先配 `SINGLENS_LLM_KEY` 或 `data/llm_key.txt`。")
            return 2
        note = note or "真实模型调用。"
        script_path = None

    rows: list[dict] = []
    t0 = time.time()
    try:
        for i, case in enumerate(cases, 1):
            row = runner.run_case(case, key=key, script_path=script_path,
                                  report=report_obj)
            rows.append(row)
            mark = "ok" if row["success"] else "FAIL"
            print(f"  [{i:02d}/{len(cases)}] {case['id']:<18} {mark:<4} "
                  f"{row['mode']:<14} {row['tools']}", flush=True)
    finally:
        if fake is not None:
            fake.terminate()
            try:
                fake.wait(timeout=5)
            except subprocess.TimeoutExpired:
                fake.kill()

    md = report.markdown(rows, mode=("offline" if a.mode == "offline" else "live"),
                         title_note=note)
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(md + f"\n\n> 用时 {time.time() - t0:.1f}s，"
                     f"生成于 {time.strftime('%Y-%m-%d %H:%M')}。\n")

    agg = report.aggregate(rows)
    print()
    print(f"  用例 {agg['n']}  成功 {agg['success_rate'] * 100:.1f}%  "
          f"工具链 {agg['tool_recall'] * 100:.1f}%  "
          f"输出校验通过 {agg['verify_pass_rate'] * 100:.1f}%  "
          f"p95 {agg['latency_p95']:.0f}ms"
          + (f"  首个已核验答案块 p50 {agg['first_delta_p50']:.0f}ms"
             if agg.get("first_delta_p50") is not None else ""))
    print(f"  报告：{a.out}")
    return 0 if agg["success_rate"] >= 1.0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
