"""
FastAPI 应用入口
"""
import asyncio
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from prometheus_fastapi_instrumentator import Instrumentator

from app.core.config import settings
from app.core.database import init_db
from app.core.logging import logger
from app.middleware.audit_middleware import AuditMiddleware
from app.middleware.rate_limit import RateLimitMiddleware


@asynccontextmanager
async def lifespan(app: FastAPI):
    from app.core.secrets_check import validate_secrets
    validate_secrets()  # S-2: 启动密钥校验
    logger.info(f"启动 {settings.APP_NAME}...")
    await init_db()
    logger.info("数据库初始化完成")

    # 并发预热模型（失败不阻塞启动）
    async def _preheat_embedding():
        try:
            from app.rag.embedding import embedding_manager
            await embedding_manager.load_model()
            logger.info("Embedding 模型预热完成")
        except Exception as e:
            logger.warning(f"预热失败: {e}")

    async def _preheat_reranker():
        try:
            from app.rag.reranker import reranker
            await reranker.load_model()
            logger.info("Reranker 模型预热完成")
        except Exception as e:
            logger.warning(f"预热失败: {e}")

    async def _preheat_llm():
        try:
            # LLM 客户端已随模块导入时 ResponseGenerator.__init__ 调用 _init_llm 完成初始化
            logger.info("LLM 客户端已随模块加载初始化")
        except Exception as e:
            logger.warning(f"预热失败: {e}")

    await asyncio.gather(
        _preheat_embedding(),
        _preheat_reranker(),
        _preheat_llm(),
        return_exceptions=True,
    )
    logger.info("应用启动预热完成")

    # 初始化 Neo4j 知识图谱索引（幂等，失败不阻塞启动）
    try:
        from app.rag.graph_init import init_graph_indexes
        await init_graph_indexes()
    except Exception as e:
        logger.warning(f"Neo4j 索引初始化失败（不阻塞启动）: {e}")

    # C1: 业务指标采集后台 task（每 30s 采集 Celery 队列长度 + DB 活跃连接数）
    # 替代 celery-worker 内的 update_business_metrics_task，确保 Prometheus scrape backend:8000 时能采到
    async def _business_metrics_collector():
        from app.workers.business_metrics_collector import collect_business_metrics
        while True:
            try:
                await collect_business_metrics()
            except Exception as e:
                logger.warning(f"业务指标采集失败: {e}")
            await asyncio.sleep(30)

    metrics_task = asyncio.create_task(_business_metrics_collector())
    logger.info("业务指标采集后台 task 已启动（30s 周期）")

    yield
    metrics_task.cancel()
    try:
        await metrics_task
    except asyncio.CancelledError:
        pass
    logger.info(f"{settings.APP_NAME} 已关闭")


app = FastAPI(
    title=settings.APP_NAME,
    description="企业知识库 Agent 系统 API",
    version="1.0.0",
    lifespan=lifespan,
    docs_url="/docs" if settings.DEBUG else None,         # S-8: 生产关闭文档
    redoc_url="/redoc" if settings.DEBUG else None,
    openapi_url="/openapi.json" if settings.DEBUG else None,
)

# S-1: 禁止 allow_origins=["*"] 与 allow_credentials=True 共存
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ALLOWED_ORIGINS,  # 白名单，不再用 ["*"]
    allow_credentials=bool(settings.CORS_ALLOWED_ORIGINS),  # 仅白名单非空时允许凭证
    allow_methods=["*"],
    allow_headers=["*"],
)

# S-4: 中间件按 LIFO 执行 (后添加=外层)。先加 Audit, 再加 RateLimit,
# 使 RateLimit 位于最外层, 被限流请求不再进入审计。
# B: 按 HTTP 方法拆分限流桶——读方法用 RATE_LIMIT_READ(放宽)，写方法沿用 RATE_LIMIT_GLOBAL(严格)。
app.add_middleware(AuditMiddleware)
app.add_middleware(
    RateLimitMiddleware,
    rate=settings.RATE_LIMIT_GLOBAL,
    per_seconds=60,
    read_rate=settings.RATE_LIMIT_READ,
    path_limits={
        "/api/v1/auth/login": (settings.RATE_LIMIT_LOGIN, 60),
        # B6: 批量上传接口走独立限流桶（通配符匹配任意 kb_id）
        "/api/v1/knowledge/bases/*/upload-batch": (settings.RATE_LIMIT_BATCH_UPLOAD, 60),
        # B: 重负载/敏感写接口——即使读方法放宽也保持严格，避免资源密集操作被刷爆
        "/api/v1/ops/backup": (5, 60),
        "/api/v1/ops/monitoring/diagnose-report": (10, 60),
        "/api/v1/ops/lora/export": (5, 60),
        "/api/v1/ops/audit/reports/generate": (10, 60),
        "/api/v1/admin/users": (30, 60),
    },
)

# Prometheus 指标暴露
instrumentator = Instrumentator(
    should_group_status_codes=True,
    should_ignore_untemplated=True,
    excluded_handlers=["/metrics", "/api/health"],
)
instrumentator.instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)


@app.get("/api/health")
async def health_check():
    return {"status": "healthy", "app": settings.APP_NAME}


# 注册路由
from app.api.v1.admin import router as admin_router
from app.api.v1.agent import router as agent_router
from app.api.v1.analytics import router as analytics_router
from app.api.v1.approval import router as approval_router
from app.api.v1.auth import router as auth_router
from app.api.v1.chat import router as chat_router
from app.api.v1.governance import graph_router as governance_graph_router
from app.api.v1.governance import router as governance_router
from app.api.v1.integrations import router as integrations_router
from app.api.v1.knowledge import router as knowledge_router
from app.api.v1.notification import router as notification_router
from app.api.v1.open_api import router as open_api_router
from app.api.v1.ops import router as ops_router
from app.api.v1.search import router as search_router
from app.api.v1.skill import router as skill_router

app.include_router(auth_router, prefix="/api/v1/auth", tags=["认证"])
app.include_router(knowledge_router, prefix="/api/v1/knowledge", tags=["知识库"])
app.include_router(chat_router, prefix="/api/v1/chat", tags=["对话"])
app.include_router(approval_router, prefix="/api/v1/approval", tags=["审批"])
app.include_router(governance_router, prefix="/api/v1/governance", tags=["治理合规"])
app.include_router(governance_graph_router, prefix="/api/v1/knowledge/graph", tags=["治理合规-图谱探查"])
app.include_router(integrations_router, prefix="/api/v1/integrations", tags=["生态对接"])
app.include_router(analytics_router, prefix="/api/v1/analytics", tags=["数据分析"])
app.include_router(admin_router, prefix="/api/v1/admin", tags=["管理"])
app.include_router(ops_router, prefix="/api/v1/ops", tags=["运维管控"])
app.include_router(skill_router, prefix="/api/v1/skill", tags=["技能市场"])
app.include_router(agent_router, prefix="/api/v1/agent", tags=["Agent"])
app.include_router(search_router, prefix="/api/v1/search", tags=["搜索"])
app.include_router(notification_router, prefix="/api/v1", tags=["通知"])
app.include_router(open_api_router, prefix="/api/v1/open", tags=["开放API"])

# Task 17 (P2-11): MCP Server SSE 挂载（mcp 未安装时跳过，不影响主应用）
try:
    from app.mcp.server import get_mcp_app

    app.mount("/mcp", get_mcp_app(), name="mcp")
except Exception as e:  # noqa: BLE001
    logger.warning(f"[main] MCP Server 未挂载（依赖缺失或初始化失败）: {e}")

# 头像等上传资源的静态服务（确保目录存在）
_avatar_dir = os.path.join(os.getcwd(), "data", "avatars")
os.makedirs(_avatar_dir, exist_ok=True)
app.mount("/data/avatars", StaticFiles(directory=_avatar_dir), name="avatars")
