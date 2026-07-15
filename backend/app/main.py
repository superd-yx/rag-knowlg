"""
FastAPI 应用入口
"""
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.core.config import settings
from app.core.database import init_db
from app.core.logging import logger


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(f"启动 {settings.APP_NAME}...")
    await init_db()
    logger.info("数据库初始化完成")
    yield
    logger.info(f"{settings.APP_NAME} 已关闭")


app = FastAPI(
    title=settings.APP_NAME,
    description="制造业知识库 Agent 系统 API",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
async def health_check():
    return {"status": "healthy", "app": settings.APP_NAME}


# 注册路由
from app.api.v1.auth import router as auth_router
from app.api.v1.knowledge import router as knowledge_router
from app.api.v1.chat import router as chat_router
from app.api.v1.approval import router as approval_router
from app.api.v1.analytics import router as analytics_router
from app.api.v1.admin import router as admin_router

app.include_router(auth_router, prefix="/api/v1/auth", tags=["认证"])
app.include_router(knowledge_router, prefix="/api/v1/knowledge", tags=["知识库"])
app.include_router(chat_router, prefix="/api/v1/chat", tags=["对话"])
app.include_router(approval_router, prefix="/api/v1/approval", tags=["审批"])
app.include_router(analytics_router, prefix="/api/v1/analytics", tags=["数据分析"])
app.include_router(admin_router, prefix="/api/v1/admin", tags=["管理"])