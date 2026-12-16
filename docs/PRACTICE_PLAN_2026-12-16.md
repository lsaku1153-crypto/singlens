# PracticePlan：从报告问答到可验证练习闭环

## 用户看到的流程

1. 在一份报告页的「05 追问」问：**“帮我定一个下一遍练习计划”**（控制台同样）。
2. Agent 调用 `propose_practice_plan`，只返回一张提案卡：
   - 目标：例如「第 1–2 个音」；
   - 动作：例如「先慢速唱这一小段」；
   - 目标：中位偏差到 30 音分内（来自现有可量化练习卡）；
   - **不落库**，界面显示「开始这个计划」按钮。
3. 用户点击按钮后，前端调用 `POST /api/session/{uid}/agent/plan/start`，服务端从当前报告重新构造并保存 `active` 计划（不接受前端传分数/目标）。
4. 用户按计划练，然后用**同一首歌/同一模板**完整重唱一遍（同一 `reference_id`）。
5. 新报告保存时 `practice_store.save` 自动通知计划服务，在同一参考音段 `from..to` 上重算指标：
   - 达标 → `status=passed`；
   - 未达标 → 保持 `active`，记录一次 attempt；
   - 没测到 → 保持 `active`，attempt `passed=null`，不冒充失败/成功。
6. 用户在新报告里问“上次计划过没过/下一步练什么”，Agent 调 `get_practice_plan_status`，
   只解释服务端返回的 `latest_attempt`、`next_action`。前端 `GET /api/session/{uid}/agent/plan?singer_id=...` 也能读同一份状态。

## 设计边界

- **同参考才可比**：`reference_id` 不同的报告不自动判定（包括为微练习新建的短模板）。
- **不是模型评分**：核心判定在 `analysis/practice_progress.py`；模型只调用工具、解释状态。
- **不自动变计划**：只由用户点「开始这个计划」落库；旧 active 计划会被新确认的计划标为 `superseded`。未达标会给出确定性的下一步提示（再练/缩小片段），需要重新确认才会产生新计划。
- **不是效果研究**：`passed` 只表示这个目标段按预设标准达标，不等于整首水平提升或真人训练有效；没有对照组。
- **隐私**：计划里不存歌词原文；只存目标段、数值和指标。删某次练习会清理其计划的 baseline 或 attempt；删歌手/清空会清空该歌手的计划。

## 主要文件

- 纯领域逻辑：`analysis/practice_progress.py`（快照/同一段复算/三值判定/next_action）
- 持久化：`web/practice_plan_store.py`；`web/practice_store.py` 新增 `practice_plan_state` 表与保存后自动 hook、删除清理
- Agent：`analysis/agent/tools_plan.py`、`analysis/agent/prompts.py` 规则 10、`web/agent_services.py` 注入
- API：`web/agent_api.py` 的 `POST /api/session/{uid}/agent/plan/start`、`GET /api/session/{uid}/agent/plan`、`done.plan_proposal`
- 前端：`web/js/data/api.js` `startPracticePlan`、`web/js/bindings.js` 报告页计划卡、`web/js/views/agent_console.js` 控制台计划卡

## 本轮验收

| 项目 | 结果 |
|---|---|
| 全量 `pytest tests -q` | **175 passed** |
| 离线 60 条 | 60/60（假模型/执行器/预算/校验） |
| `experiments/_verify_agent_api.py` | **30/30**，其中 ⑦ 覆盖提案→确认→新报告自动 passed→Agent 读取 |
| 浏览器冒烟（Playwright，临时断言） | 计划卡出现；点击「开始这个计划」显示“计划已开始”；数据库新增 1 个 active 计划；无 pageerror |
| 在线评测（最终代码最新一轮） | 56 题固定集 **55/56**（98.2%），循环 p50 3011 / p95 4434 ms（54 agent + 1 repair + 1 预期规则兜底；前一轮 56/56，失败是模型没有调 get_profile，属工具选择波动）；匿名真实歌曲 **10/10**，p50 3531 / p95 12081 ms。见 `AGENT_EVAL_2026-12-16_practiceplan.md` / `AGENT_EVAL_HOLDOUT_2026-12-16_practiceplan.md` |
| 同集单次 A/B（最终代码） | Agent 自动评测三项全过 **55/56**，整份报告一次输入 **39/56**；p50 3.46s vs 2.05s，p95 5.91s vs 2.99s（Agent 更准但更慢）。见 `AGENT_AB_2026-12-16_practiceplan.md` |

验证过程不是“一跑就满分”：最终代码的 holdout 在复跑中出现过 8/10、9/10，追查后都不是新增幻觉，而是校验器的误杀：把“一两/1、2”口语计数当编造数字、用数值容差把“第 99 句”匹配成禁词“100 分”、以及“没法告诉你第 99 句”的诚实否定没被识别。三者都补了单测后重跑，最后单次 10/10。因此简历只能写“单次在线 10/10”，不能外推成稳定 100%。

## 还没做（答辩时诚实说）

- 还没有把微练习短模板映射回原参考音段，所以微练习那一次暂不自动计入计划 attempt。
- 未达标后的“改动作/缩目标”目前只给确定性的 next_action，不会自动生成新计划；要用户再次确认。
- 没有真人随机对照/多轮效果研究；不能写“练习效果提升 X%”。
- 旧报告没有 `practice_card.success` 时，计划提案返回不可用，不硬造成功标准。
