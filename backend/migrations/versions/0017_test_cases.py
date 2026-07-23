"""新增 ops_test_cases 表：结构化测试用例元数据管理

区别于 ops_test_runs（测试运行结果记录），ops_test_cases 存储测试用例本身：
- name/description: 用例名称与描述
- type: functional/integration/performance/security/smoke
- module: chat/knowledge/approval/rag/audit/ops/auth/general
- priority: P0/P1/P2/P3
- steps/expected_result/preconditions: 测试步骤与期望
- tags: 自定义标签数组
- script_path: 实际测试脚本路径（如 backend/tests/integration/test_xxx.py::test_func）
- auto: 是否自动化用例
- status: active/disabled

迁移同时插入若干初始用例（含向量检索失败模拟用例），便于用户开箱即用。

Revision ID: 0017
Revises: 0016
Create Date: 2026-07-21
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0017"
down_revision: Union[str, None] = "0016"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ops_test_cases",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("type", sa.String(20), nullable=False, server_default="functional"),
        sa.Column("module", sa.String(50), nullable=False, server_default="general"),
        sa.Column("priority", sa.String(5), nullable=False, server_default="P1"),
        sa.Column("preconditions", sa.Text(), nullable=True),
        sa.Column("steps", postgresql.JSON(astext_type=sa.Text()), nullable=True, server_default=sa.text("'[]'::json")),
        sa.Column("expected_result", sa.Text(), nullable=True),
        sa.Column("tags", postgresql.JSON(astext_type=sa.Text()), nullable=True, server_default=sa.text("'[]'::json")),
        sa.Column("script_path", sa.String(500), nullable=True),
        sa.Column("auto", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("status", sa.String(10), nullable=False, server_default="active"),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("name", "module", name="uq_test_cases_name_module"),
    )
    op.create_index("ix_ops_test_cases_type", "ops_test_cases", ["type"])
    op.create_index("ix_ops_test_cases_module", "ops_test_cases", ["module"])
    op.create_index("ix_ops_test_cases_status", "ops_test_cases", ["status"])

    # 插入初始测试用例数据
    # 注意：使用 raw SQL 避免 ORM 依赖，created_by 留空（系统初始化数据）
    op.execute("""
        INSERT INTO ops_test_cases (id, name, description, type, module, priority, preconditions, steps, expected_result, tags, script_path, auto, status, created_at, updated_at) VALUES
        (
            gen_random_uuid(),
            '向量检索失败模拟-AI诊断链路验证',
            '模拟 Milvus 向量检索失败，验证：1) chat_traces 表中 vector_search 节点状态为 failed；2) 失败节点的 error_message 完整写入；3) AI 诊断 SSE 接口 /ops/traces/{trace_id}/nodes/vector_search/diagnose 返回结构化诊断报告（含可能原因、处理建议、上下游影响）；4) 单点失败不中断主链路（keyword_search 仍可降级召回）。',
            'integration',
            'rag',
            'P0',
            '1. 后端容器正常运行；2. Milvus 容器正常运行；3. 已登录管理员账号；4. 知识库中已存在制造业相关文档。',
            '["登录获取 access_token", "创建新会话", "发送包含 SIMULATE_VECTOR_FAILURE 标记的知识问答（如：工业机器人的安全操作规程 SIMULATE_VECTOR_FAILURE）", "查询 /ops/traces 获取最新 trace_id", "查询 /ops/traces/{trace_id} 获取节点列表，确认 vector_search 节点为 failed", "调用 /ops/traces/{trace_id}/nodes/vector_search/diagnose SSE 接口，收集诊断输出", "校验诊断文本包含「节点信息」「可能原因」「处理建议」「上下游影响」4 个章节"]',
            '1. vector_search 节点 status=failed，error_message 包含模拟的「Milvus 连接超时」；2. AI 诊断 SSE 流式输出包含 meta/chunk/done 事件；3. 诊断文本长度 >500 字符；4. 下游 keyword_search/graph_search/rerank/llm_generate 节点仍为 success（降级召回）；5. 清理 SIMULATE_VECTOR_FAILURE 注入代码后系统恢复正常。',
            '["rag", "trace", "ai-diagnose", "failure-injection"]',
            'backend/tests/integration/test_vector_search_failure.py',
            true,
            'active',
            NOW(),
            NOW()
        ),
        (
            gen_random_uuid(),
            '闲聊话题兜底话术验证',
            '验证闲聊问题（天气/笑话/NBA/电影/股市等）走 chitchat 链路返回统一兜底话术，不走 RAG 不调 LLM 生成，TTFT <50ms。',
            'functional',
            'chat',
            'P0',
            '1. 后端容器正常运行；2. 已登录账号；3. CHAT_ANSWER_CACHE_ENABLED=true。',
            '["登录获取 access_token", "发送闲聊问题（如：今天天气如何 / 讲1个笑话 / NBA总决赛谁赢了）", "收集 SSE 流式响应 token 内容", "校验响应内容为固定兜底话术", "查询 /ops/traces 确认 intent=chitchat，cache_exact/cache_semantic/vector_search 等节点为 skipped"]',
            '1. 响应内容为：您好！我无法回答您的问题。我可以提供制造业相关的知识问答、设备维护规程查询和工艺流程咨询等服务。\n\n请问您有什么关于制造业的知识库相关问题吗？；2. intent_recognition 节点为 success，intent=chitchat；3. RAG 节点全部 skipped。',
            '["chat", "intent", "chitchat", "fallback"]',
            NULL,
            false,
            'active',
            NOW(),
            NOW()
        ),
        (
            gen_random_uuid(),
            '语义缓存命中验证',
            '验证相同语义的不同表述问题能命中语义缓存（pgvector cosine >= 0.95），跳过 RAG/LLM 直接返回缓存答案。',
            'integration',
            'chat',
            'P1',
            '1. SEMANTIC_CACHE_ENABLED=true；2. 已有一条 query_cache 记录；3. BGE-M3 模型正常加载。',
            '["提问问题 A（如：系统的核心功能包括哪些方面），触发完整 RAG+LLM 链路写入 query_cache", "提问与 A 语义相似但表述不同的问题 B（如：系统都有哪些核心功能）", "查询 /ops/traces 确认 cache_semantic 节点为 success，similarity >= 0.95", "校验响应内容与 A 一致"]',
            '1. 第二次提问的 cache_exact 节点为 skipped（hash 不同）；2. cache_semantic 节点为 success，similarity >= 0.95；3. vector_search/llm_generate 节点为 skipped；4. 响应内容与第一次一致。',
            '["cache", "semantic", "pgvector"]',
            NULL,
            false,
            'active',
            NOW(),
            NOW()
        ),
        (
            gen_random_uuid(),
            '知识审批多级审核流程验证',
            '验证知识项审批流程支持 初审→复审→发布 三级人工审核，非当前审批人无法操作（403）。',
            'integration',
            'approval',
            'P0',
            '1. ApprovalWorkflow 表已配置三级流程；2. 至少 2 个不同角色的审批账号；3. 待审批的知识项已存在。',
            '["以提交者身份提交知识项审批 /approval/submit/{knowledge_id}", "以初审人身份调用 /approval/{request_id}/approve（带 remarks）", "尝试以复审人身份在初审前 approve（应返回 403）", "以复审人身份 approve", "校验知识项状态变为 published"]',
            '1. ApprovalRequest 状态经历 pending → initial_reviewed → secondary_reviewed → published；2. ApprovalRecord 表生成 3 条审核记录；3. 非当前审批人调用 approve 返回 403。',
            '["approval", "workflow", "permission"]',
            'backend/tests/integration/test_approval_workflow.py',
            true,
            'active',
            NOW(),
            NOW()
        ),
        (
            gen_random_uuid(),
            '知识版本管理与回滚验证',
            '验证知识项修改时自动创建新版本，支持版本差异对比与回滚。',
            'functional',
            'knowledge',
            'P1',
            '1. 已存在知识项；2. 知识项已有至少 1 个历史版本。',
            '["查询知识项当前版本内容", "修改知识项内容（触发新版本创建）", "查询版本列表确认新增版本", "调用版本差异对比接口 diff(v1, v2)", "回滚到 v1", "校验当前内容恢复为 v1"]',
            '1. 修改后 version 字段 +1；2. diff 接口返回新增/删除/修改的行；3. 回滚后 version 回到 v1，内容一致。',
            '["knowledge", "version", "rollback"]',
            NULL,
            false,
            'active',
            NOW(),
            NOW()
        ),
        (
            gen_random_uuid(),
            'TTFT 性能基准测试',
            '测量对话首 token 响应时间（TTFT），验证 95% 分位 < 2s（缓存命中场景 < 100ms）。',
            'performance',
            'chat',
            'P1',
            '1. 后端预热完成（LLM/Embedding/Reranker 模型已加载）；2. Redis 正常运行；3. Postgres 正常运行。',
            '["准备 10 个制造业相关问题", "串行发送每个问题，记录每个请求的 TTFT（从请求发出到首个 token 事件的时间）", "计算 P50/P95/P99", "发送一个重复问题（应命中缓存），记录 TTFT"]',
            '1. 首次提问 P95 TTFT < 2000ms；2. 缓存命中场景 TTFT < 100ms；3. intent_recognition 耗时 < 500ms（规则路径 < 5ms）。',
            '["performance", "ttft", "benchmark"]',
            'backend/tests/benchmark/test_benchmark.py',
            true,
            'active',
            NOW(),
            NOW()
        ),
        (
            gen_random_uuid(),
            '越权访问校验',
            '验证普通租户用户无法访问其他租户的会话/知识库/审批记录，越权访问返回 404（不泄露存在性）。',
            'security',
            'auth',
            'P0',
            '1. 至少 2 个不同租户的用户账号；2. 每个租户至少 1 个会话与 1 个知识库。',
            '["以租户 A 用户登录获取 token_A", "以租户 B 用户登录获取 token_B", "用 token_A 创建会话 session_A", "用 token_B 尝试访问 session_A（应返回 404）", "用 token_B 尝试访问租户 A 的知识库（应返回 404）"]',
            '1. 跨租户访问会话返回 404；2. 跨租户访问知识库返回 404；3. 审计日志记录越权尝试。',
            '["security", "tenant", "permission"]',
            'backend/tests/integration/test_auth.py',
            true,
            'active',
            NOW(),
            NOW()
        ),
        (
            gen_random_uuid(),
            '系统健康检查冒烟测试',
            '验证所有核心服务（backend/frontend/postgres/redis/milvus/es/ollama）容器健康，核心 API 可访问。',
            'smoke',
            'ops',
            'P0',
            '1. docker compose up 启动所有服务；2. 等待所有容器 health 状态为 healthy。',
            '["调用 /api/health 检查后端健康", "调用 /api/v1/auth/login 验证认证可用", "调用 /api/v1/knowledge/bases 验证 DB 连接", "调用 /api/v1/ops/monitoring/overview 验证 Prometheus 连接", "检查 Milvus/ES/Redis 连接（通过 ops/monitoring/services）"]',
            '1. /api/health 返回 200；2. 登录成功返回 token；3. 知识库列表接口返回 200；4. 所有核心容器状态为 healthy。',
            '["smoke", "health", "deployment"]',
            'backend/tests/integration/test_health.py',
            true,
            'active',
            NOW(),
            NOW()
        ),
        (
            gen_random_uuid(),
            '对话链路追踪 13 节点完整性验证',
            '验证一次完整对话请求产生 13 个 trace 节点（session_check → intent_recognition → cache_exact → cache_semantic → query_rewrite → embedding → vector_search → keyword_search → graph_search → rerank → rag_retrieval → llm_generate → persist），节点状态与耗时正确记录到 chat_traces 表。',
            'integration',
            'ops',
            'P0',
            '1. 已登录账号；2. chat_traces 表已建表；3. 知识库中有制造业文档。',
            '["登录获取 token", "发送一个制造业知识问答请求", "查询 /ops/traces 获取最新 trace_id", "查询 /ops/traces/{trace_id} 获取节点列表", "校验节点数量为 13", "校验节点顺序与定义一致", "校验每个节点有 duration_ms 与 status"]',
            '1. trace 节点数量 = 13；2. 节点顺序与 NODE_DEFINITIONS 一致；3. 失败节点 error_message 不为空；4. user_query 与 intent 字段已写入。',
            '["trace", "observability"]',
            NULL,
            false,
            'active',
            NOW(),
            NOW()
        )
    """)


def downgrade() -> None:
    op.drop_index("ix_ops_test_cases_status", table_name="ops_test_cases")
    op.drop_index("ix_ops_test_cases_module", table_name="ops_test_cases")
    op.drop_index("ix_ops_test_cases_type", table_name="ops_test_cases")
    op.drop_table("ops_test_cases")
