# Release Notes（版本记录）

> 本文件记录各版本快照，配合 Git Tag 使用，供后续回滚基准。
> 回滚代码：`git reset --hard <tag>` 或 `git checkout <tag>`。

---

## v2（2026-09-08）· 分支：dev

**版本锚点**：Git Tag `v2`（已推送至 `origin`）

**变更内容**：
- `feat(ops)` 运维测试数据租户隔离：`ops_test_runs / ops_test_suites / ops_test_baselines / ops_test_cases` 新增 `tenant_id` 列（索引），测试用例/套件/基线/运行记录按租户过滤，避免跨租户泄漏（迁移 `0053_ops_tenant_isolation`）。
- `feat(agent)` Agent 模板列表按租户隔离：仅系统模板 + 同租户自定义模板可见，与 `/templates` 口径一致。
- `feat(analytics)` 数据看板新增"反馈覆盖率"指标（有反馈的 assistant 消息占比，衡量评估样本充足度）。
- `docs` README 补充检索链路能力说明（意图识别两级分类、阈值过滤抑制幻觉等）。

**涉及变更文件（本版本）**：
- `backend/migrations/versions/0053_ops_tenant_isolation.py`（新增）
- `backend/app/api/v1/ops.py`、`backend/app/models/ops.py`
- `backend/app/api/v1/agent.py`
- `backend/app/api/v1/analytics.py`、`frontend/src/app/analytics/page.tsx`、`frontend/src/types/index.ts`
- `backend/app/rag/retriever.py`、`README.md`

**回滚方式**：
- 代码：`git reset --hard v2`
- 数据库：若已应用迁移 0053，需回滚 `alembic downgrade 0052`

---

## 历史记录

_（v1 之前的版本未纳入本文件管理；如需回滚到更早版本，请以 `git log` / 既有提交为准。）_