# PracticePlan 闭环设计（2026-12-16）

## 目标

把 SingLens 从“报告证据问答”推进到最小可验证的陪练闭环：

> 选一个当前最该练的可量化小段 → 用户确认计划 → 按计划练并重唱**同一参考** → 新报告保存时自动复测同一段 → Agent 读取达标结果与下一步。

不做：多 Agent、自动修改教学策略、跨歌比较、让模型写分数、在浏览器 `sessionStorage` 存唯一状态。

## 方案取舍

1. **只做计划提案 + 用户确认**：与 `propose_preference` 一致，模型不能直接写计划。`POST /api/session/{uid}/agent/plan/start` 从服务端当前报告重建计划，不接受客户端传的 before/target/成功标准。
2. **以同 `reference_id` 的新报告作为一次 attempt**：同歌/同模板才同一把尺。微练习会新建短模板，其指标和原参考不直接可比，MVP 不把它自动算作该计划的 attempt。
3. **确定性判定**：`analysis/practice_progress.py` 复用 `practice_card.success` 的 metric/op/target，与 `practice_plan._card_for_span` 同定义，输出三值 `passed=True/False/None`（None=没测到）。模型只解释。
4. **持久状态在服务端**：SQLite 新表 `practice_plan_state`，包含 `plan_id, singer_id, reference_id, baseline_uid, status, plan_json, attempts_json, created_at, updated_at`。删除会话/歌手/清空同步清理。

## 数据流

1. `propose_practice_plan` → `web.agent_services` 注入的 `practice_plan_store.proposal_for_session`
2. `analysis.practice_progress.snapshot_plan` 读当前 `practice_card`；缺可量化目标/成功标准/参考身份或 baseline 已达标 → 返回不可用
3. 前端（报告页与 `/agent` 控制台）只在 `done.plan_proposal` 上渲染「开始这个计划」，点击 → `POST /api/session/{uid}/agent/plan/start`
4. `start_plan` 替换同歌手/同参考旧 active 为 `superseded`，保存新 `active` 计划
5. `practice_store.save` 落库新报告后调用 `practice_plan_store.on_report_saved`：同歌手、同 `reference_id`、非 baseline、报告时间 >= 计划创建时间 → `evaluate_attempt`
6. 达标 → `status=passed`；未达标/未测到 → 保持 `active`，attempts 追加/去重；同报告重存不会重复追加
7. `get_practice_plan_status` → 返回 plan/target/before/latest_attempt/attempt_count/next_action，模型据此回答。

## API

- `POST /api/session/{uid}/agent/plan/start`：body `{singer_id}`；成功 `data.plan` 为 active 计划；不可执行返回 409 `PLAN_UNAVAILABLE`。
- `GET /api/session/{uid}/agent/plan?singer_id=...`：返回 `{available, plan?}`；继承 `/api/session` 的登录与归属校验。
- `/api/session/{uid}/agent/chat` 的 `done` 增加 `plan_proposal`（仅 `propose_practice_plan` 返回可用提案时）；原 SSE 事件形状不变。

## 测试

- `tests/agent/test_practice_progress.py`：快照、目标段、三值判定、before/after/delta、不持久化歌词原文。
- `tests/platform/test_practice_plan_store.py`：提案不落库、确认后 supersede、已达标拒绝、同参考自动复测、不同参考忽略、重复保存不重复 attempt、删除清理。
- `tests/agent/test_plan_tools.py`：工具注册/服务注入/错误收敛。
- `tests/platform/test_agent_plan_api.py`：确认与状态 HTTP 端点。
- `experiments/_verify_agent_api.py` ⑦：假模型完整走 proposal → done.plan_proposal → start → 新报告自动 passed → Agent 读取状态。
- 浏览器冒烟：报告页计划卡渲染、点击「开始这个计划」后落库、无 pageerror（临时探针，不入产品代码）。

## 限制

- 只支持能定位到同一参考音段且有 `success` 的 `practice_card`；旧报告缺卡/缺标准的返回不可用。
- 自动状态是“该目标段是否达标”，不是整首水平提升、不是学习效果因果证明；无真人对照。
- 未通过计划自动生成新的训练策略；连续失败时给确定性 `next_action` 提示，需要用户确认新计划。
- 仅同参考自动复测；微练习短模板需另做映射才可纳入。
