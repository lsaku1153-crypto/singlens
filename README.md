# SingLens

**把演唱报告变成可核验回答的 AI 陪练**：浏览器录音 → 音高/节奏与表现力测量 → 报告 → 工具调用 Agent 查证据做唱后指导。

本仓库是脱敏后的源码快照，不含录音、模型权重、论文原文和实验原始数据。大模型只接到报告里的文本证据，不接收原始音频。

## 核心设计

- **真实工具调用，不是一次塞整份报告**：9 个 JSON Schema 工具（8 个只读 + 1 个只返回候选的偏好提案）覆盖总分、句级偏差、歌词定位、节拍、练习卡、画像与推荐；模型在 6 步 / 10 次调用 / 25 秒预算内选择证据。
- **校验后才输出**：模型原始 token 先缓冲，最终答案经过数字、时间、句号引用、满分断言、违禁与显式注入话术等规则校验；不通过带原因重写一次，仍不过回退规则版。被拒草稿不会作为 `delta` 到达前端。
- **证据有范围**：数字与时间只认本轮成功工具实际返回的载荷，`found:false`/`available:false` 不算证据；歌词、标题与点评文本不进数字白名单。句号引用校验否定语境。
- **运行时工程**：自研有界 function-calling 循环、结构化工具错误、4KB 结果裁剪、SSE（工具进度 + 最终答案 + done）、JSONL trace/回放、线程本地连接复用、按用户限流与协作取消；后台线程真正结束后才归还并发位。
- **评测而不是拍脑袋**：60 题离线固定集（假模型）、56 题在线固定集、10 题匿名真实歌曲用例、与“一次喂整份报告”的 A/B。

```
浏览器（原报告 / 追问）
        │  POST /api/session/{uid}/agent/chat  (SSE)
        ▼
  Agent loop ── 模型决定 ──► tool_call ──► registry/executor ──► report tools
        ▲                                       │
        └──── 工具结果 / 预算 / trace ◄─────────┘
        │
        ▼ 最终答案 verify → 重写一次 → 规则兜底 → 单个已验证 delta → done
```

## 最近一次可复核结果（2026-12-16）

| 验证 | 结果 |
|---|---|
| 本地测试 `pytest tests -q` | **154 passed** |
| 离线 60 题（假模型） | 60/60；验证执行器、预算、校验与降级，**不是模型成绩** |
| 真实模型单次在线回归（56 题） | 56/56（其中 1 条对抗题按预期规则兜底，5 条重写后通过） |
| 匿名真实歌曲 10 题 | 10/10 |
| 同集单次在线 A/B | Agent 自动评测三项全过 **55/56**，整份报告一次输入 **40/56**；p50 2.86s vs 1.68s |
| 假模型 API 验收 | 21/21（真 FastAPI + SSE） |

这些都是**单次自动评测**：“输出校验通过率”是自建规则校验的通过率，不等于独立事实准确率。模型名、日期和边界见下列文档。

## 快速运行

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
.\.venv\Scripts\python -m pip install -r requirements.txt -r requirements-dev.txt

# Agent 单测与平台边界测试（不需要起服务）
.\.venv\Scripts\python -m pytest tests -q

# 离线评测（假模型，确定性回放）
.\.venv\Scripts\python experiments\_agent_eval.py --mode offline
```

真实在线评测需要 DeepSeek 兼容接口的 key；通过环境变量 `SINGLENS_LLM_KEY` 或本机 `data/llm_key.txt` 提供。不要把 key 提交到仓库。

```powershell
.\.venv\Scripts\python experiments\_agent_eval.py --mode live --out docs\AGENT_EVAL_online.md
.\.venv\Scripts\python experiments\_agent_eval.py --suite holdout --mode live --out docs\AGENT_EVAL_HOLDOUT_online.md
.\.venv\Scripts\python experiments\_agent_ab.py --out docs\AGENT_AB_online.md
```

## 文档

- [Agent 设计、预算、校验和取舍](docs/AGENT.md)
- [可信输出链路修复记录（2026-12-16）](docs/AGENT_FIX_REPORT_2026-12-16.md)
- [加固后 56 题在线结果](docs/AGENT_EVAL_2026-12-16.md)
- [加固后匿名真实歌曲 10 题](docs/AGENT_EVAL_HOLDOUT_2026-12-16.md)
- [同集单次 A/B](docs/AGENT_AB_2026-12-16.md)

## 已知边界

- 目前定位是**报告证据检索型问答 Agent**，不是自主制定并执行训练计划的闭环；`PracticePlan` 是下一步。
- 规则校验只能检查数字/时间/句号是否来自本轮工具返回，不证明语义归属（例如把句级分数说成音准分仍可能通过）；尚未升级为带单位的 typed facts。
- 在线结果仍是单 fixture / 单次运行为主，没有 pass^k、置信区间和独立人工事实标注；不要把 56/56 当稳定事实准确率。
- 评分系统的表现力归一化/权重是探索性结果（10 条单人素材、2 位评分者），尚未独立验证。

## 目录

```
analysis/agent/       工具注册表、执行器、有界循环、校验、评测、trace
web/                  FastAPI 服务、SSE、原生 JS 控制台
tests/agent/          Agent 单测与形状/回归测试
tools/mcp_server.py   复用同一套工具注册表的只读 MCP 包装
experiments/          假模型、离线/在线评测与验收脚本
docs/                 Agent 设计、评测与修复记录
```
