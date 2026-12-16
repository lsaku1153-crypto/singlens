# PracticePlan 闭环实现计划（已执行）

> 2026-12-16 晚。按垂直切片 TDD 实现：先纯逻辑→SQLite 状态/复测→工具/服务→HTTP/前端→假模型与浏览器验收。

- [x] 纯逻辑 `analysis/practice_progress.py`：`snapshot_plan / check_success / segment_metrics / evaluate_attempt / next_action`
- [x] `tests/agent/test_practice_progress.py`（5 tests）：达标/未达标/没测到/结构缺失/不存歌词
- [x] SQLite `practice_plan_state` + `web/practice_plan_store.py`：提案、确认、自动复测、状态查询、删除清理
- [x] `practice_store.save` 自动 hook `on_report_saved`；同参考过滤、baseline 排除、attempt 去重
- [x] `tests/platform/test_practice_plan_store.py`（8 tests）
- [x] Agent 工具 `analysis/agent/tools_plan.py` + `__init__` + `agent_services.build(report=...)`
- [x] `tests/agent/test_plan_tools.py`（4 tests）
- [x] `POST/GET /api/session/{uid}/agent/plan[/start]`，`done.plan_proposal`，鉴权继承
- [x] `tests/platform/test_agent_plan_api.py`（1 test）
- [x] 报告页 `05 追问` 与控制台渲染「开始这个计划」，点击才落库
- [x] `experiments/_verify_agent_api.py` ⑦：假模型完成 proposal→确认→自动 passed→读取，总计 30/30
- [x] 浏览器冒烟：计划卡出现、确认按钮成功、无 pageerror
- [x] 全量测试 175 passed；离线 60/60
- [ ] 独立真人对照/微练习短模板映射/自动生成新策略：明确不做进本轮
