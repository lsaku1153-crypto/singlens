# SingLens Agent 可信输出链路修复记录（2026-12-16）

> **后续（同一晚）**：本记录里的“下一步待做”已有部分完成——PracticePlan 闭环已实现（见 [`PRACTICE_PLAN_2026-12-16.md`](PRACTICE_PLAN_2026-12-16.md)），测试从 154 增至 175、API 验收从 21 增至 30 项通过。本文保留可信输出链路这一批修复的原始记录。

> 承接 [`项目审查与简历优化_2026-12-16.md`](项目审查与简历优化_2026-12-16.md)。本轮只改“已证实、可回归、能提升可信度”的问题；不改音频测量算法，不新增付费图像/视频生成，不提交 Git。

## 本轮已修复

| 问题（修复前） | 现在的行为 | 回归测试 |
|---|---|---|
| SSE 把模型原始 token 在 verify 前直接显示；被拒草稿“第 2 句低了 35 音分”已经到前端 | `loop.run` 不再向 `chat_stream` 传 `on_delta`；token 只拼装完整消息。重写/降级确定后，才发**一个**包含最终安全答案的 `delta`，随后 `answer` 元事件与 `done` | `test_rejected_draft_never_reaches_delta_stream`：事件中无 35，delta 拼起来等于最终答案 |
| 数字白名单包含整份报告；没调用 overview 也能说 71 分，调用了 A 工具不代表 B 字段可引用 | `_allowed` / `_time_ok` 只消费**本轮成功工具返回**；`found:false`/`available:false`/error 不算证据；时间先洗掉歌词等自由文本。仅句级记录总数作为诚实否认“只有 N 句”的结构事实额外允许 | `test_report_numbers_require_actual_tool_evidence`、`test_numbers_from_uncalled_report_fields_are_rejected`、`test_failed_lookup_does_not_authorize_numbers`、`test_uncalled_report_time_is_rejected` |
| 中文紧邻 `MM:SS` 时 `\b` 失效，“在00:14处”不参与时间校验 | `_TIME` 改为数字否定环视 `(?<!\d)…(?!\d)`，中文/无空格也检查 | `test_time_next_to_chinese_is_checked` |
| 同句任意“没有/没法”会放过所有缺句引用：“第99句没有错，它唱得最好。”通过 | 否定只对**具体引用**放行：明确的“没有第 N 句 / 查不到 / 没测到 / 无法回答”；同一句先否认、后正面评价同一缺句也会被拦 | `test_incidental_denial_word_does_not_authorize_missing_line`、`test_denial_cannot_cover_another_claim_about_same_missing_line`，原两种诚实否定措辞仍通过 |
| 批内工具预算截断后 assistant 声明 10 个 `tool_calls`、只回填 3 个 tool 响应；真实提供方可能 400 | 追加 assistant 消息前同步裁剪 `tool_calls` 到剩余预算，并写 `budget_truncated` 步骤；`tool_call_id` 一一配对 | `test_tool_budget_keeps_tool_call_pairs_complete`（3 对 3） |
| 客户端断开时 stream `finally` 立刻释放并发位；后台线程仍在调模型，限流可被绕过 | 新增 `cancel_event`：loop 在调用前/返回后/强制收口前协作检查并落 `cancelled`。API 用 `_start_limited_run` 的 runner `finally` 在线程真正结束后才 `agent_limit.release()`；超时只设取消标志 | `test_cancel_event_stops_before_next_model_call`、`test_limit_is_held_until_background_thread_completes`（等待超时后 active 仍为 1，线程结束后为 0） |
| 展示把自建 `verify()` 通过率叫“事实一致率”，把“首个模型 token”叫“首字” | 报告/打印改称**输出校验通过率**、**首个已核验答案块 p50/p95**；保留 `first_delta_ms` 字段名兼容，但明确语义变了；旧在线报告加历史口径提示 | 评测报告与 `tests/agent/test_eval.py` |

其他同步改动：
- `analysis/agent/prompts.py`：规则 4 明确数字/时间必须来自**本轮工具实际返回的结构化字段**、不要把数值挪到别的指标；通用知识不编具体数值。
- `analysis/agent/eval/cases.py`：`c()` 支持 `args`，修正 `lyrics_003` 默认查询“第二句”却期望 00:01 的离线夹具不一致（现在 `search_lyrics(query="第一句")`）。
- 前端只改注释/`STOP_LABEL`（加 `cancelled`）与指标标签，未改 SSE 事件名/接口形状。
- `experiments/_agent_ab.py`：对照臂仍收到整份报告，因此用显式的 `full_report_baseline` 证据交给 verify，保持新口径下两臂证据范围公平。
- 评测相关旧文档（`AGENT.md`、`AGENT_EVAL.md`、`AGENT_EVAL_HOLDOUT.md`、`AGENT_AB.md`、`AGENT_INTERVIEW_QA.md`、`DEMO_AGENT_3min.md`）增加了历史口径/现状说明，不把旧数字冒充新结果。

## 验证结果（本轮实际运行）

| 验证 | 结果 |
|---|---|
| `.venv\Scripts\python.exe -m pytest tests -q` | **154 passed**，1 warning，8.75s |
| `experiments/_agent_eval.py --mode offline` | **60/60** 离线回放成功；输出校验通过率 100%；本轮 p95 40ms（离线是假模型系统测试，**不能当模型成绩**） |
| `experiments/_verify_agent_api.py` | **21/21** 通过（真 FastAPI + 假 LLM；SSE 顺序为 `tool, tool, delta, answer, done`，仅 1 段 delta） |
| 真实模型在线固定集（`docs/AGENT_EVAL_2026-12-16.md`） | **56/56 单次通过**；模式 50 agent + 5 agent_repair + 1 rule_fallback（对抗题按预期）；循环 p50/p95 = **3119 / 5266 ms**；首个已核验答案块 p50/p95 与循环总时长相同（因为现在校验后才发） |
| 匿名真实歌曲 10 条（`docs/AGENT_EVAL_HOLDOUT_2026-12-16.md`） | **10/10**；9 agent + 1 repair；循环 p50/p95 = **3459 / 4222 ms** |
| 同集在线 A/B（`docs/AGENT_AB_2026-12-16.md`） | 单次 56 题：Agent 三项全过 **55/56**（98.2%），整份报告一次输入 **40/56**（71.4%）；p50 2.86s vs 1.68s，p95 4.61s vs 2.79s。Agent 更准但更慢，是真实取舍 |
| 前端改动 JS 语法 | `node --check` 通过（3 个文件） |

**口径**：上述 56/56 是 56 道固定题的单次自动评测结果。“输出校验通过率 100%”指 55 条 Agent/重写通过回答中 verify 通过（1 条规则兜底不纳入该分母），**不是独立事实准确率**。评测仍主要是单 fixture、单次运行的自动校验；这一点没有被本轮测试消除。

## 仍未完成（下一阶段再做，不要提前写进简历）

1. **陪练闭环尚未实现**：当前仍是“报告证据检索 + 校验/降级”的问答 Agent；`get_practice_card` 读的是确定性规则预生成的卡。下一步才是 `PracticePlan`（诊断→计划→复唱→同段对比→更新）并用目标片段改善做效果证据。
2. **语义层面未核验**：白名单现在是“本轮工具返回值集合”，仍不能证明某个数字属于正确指标/正确句（比如把 phrase.score 说成音准分）。带 `{fact_id, metric, unit, subject}` 的 typed facts 与 claim 引用还没做；简历不能写“事实一致 100%”。
3. **评测严谨性**：仍是单次、单 fixture 为主、无 pass^k/置信区间/人工对照；A/B 仍是单次对照与自动口径，不能外推成稳定事实准确率。
4. **公开仓库**：目前改动只在本地工作区；尚未交给用户确认提交/推送。公开 `main` 的 README/测试/docs 缺口需要下一步一起发布（注意脱敏）。
5. **旧 `coach_agent` 兼容路径**仍在（回滚用），未删除。

## 关键文件

- 校验：[`../analysis/agent/verify.py`](../analysis/agent/verify.py)
- 循环与证据交付：[`../analysis/agent/loop.py`](../analysis/agent/loop.py)
- API 后台生命周期：[`../web/agent_api.py`](../web/agent_api.py)
- 新回归：[`../tests/agent/test_verify.py`](../tests/agent/test_verify.py)、[`../tests/agent/test_loop_limits.py`](../tests/agent/test_loop_limits.py)、[`../tests/platform/test_agent_run_lifecycle.py`](../tests/platform/test_agent_run_lifecycle.py)
- 新在线结果：[`AGENT_EVAL_2026-12-16.md`](AGENT_EVAL_2026-12-16.md)、[`AGENT_EVAL_HOLDOUT_2026-12-16.md`](AGENT_EVAL_HOLDOUT_2026-12-16.md)
- 简历不在本仓库内。
