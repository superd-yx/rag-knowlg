"""
应用配置管理
"""
from pydantic_settings import BaseSettings
from pydantic import field_validator
from typing import Optional, List


class Settings(BaseSettings):
    # 应用
    APP_NAME: str = "制造业知识库Agent"
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"

    # 跨域允许来源 (CORS) - 环境变量须用 JSON 数组格式, 例如: ["http://localhost","https://kb.example.com"]
    # .env 文件中写: CORS_ALLOWED_ORIGINS=["http://localhost"]
    CORS_ALLOWED_ORIGINS: List[str] = []

    @field_validator("CORS_ALLOWED_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v):
        """支持 JSON 数组(来自环境变量) 或 逗号分隔字符串(来自 .env 默认值) 两种格式"""
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("["):
                import json
                try:
                    return json.loads(v)
                except Exception:
                    pass
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v

    # 登录安全策略
    LOGIN_MAX_FAILURES: int = 5
    LOGIN_LOCK_MINUTES: int = 15
    PASSWORD_MIN_LENGTH: int = 8

    # 速率限制 (每分钟每 IP 请求数)
    RATE_LIMIT_GLOBAL: int = 100
    RATE_LIMIT_LOGIN: int = 10

    # 数据库
    DATABASE_URL: str = "postgresql+asyncpg://rag_user:rag_password@localhost:5432/rag_knowlg"
    # DB_PASSWORD 单独维护, 与 DATABASE_URL 中的密码须保持一致; 启动时由 secrets_check.py 校验
    DB_PASSWORD: str = ""

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # Milvus
    MILVUS_HOST: str = "localhost"
    MILVUS_PORT: int = 19530

    # MinIO
    MINIO_ENDPOINT: str = "localhost:9000"
    MINIO_ACCESS_KEY: str = "minioadmin"
    MINIO_SECRET_KEY: str = "minioadmin"
    MINIO_BUCKET: str = "rag-knowlg"
    MINIO_SECURE: bool = False

    # Elasticsearch
    ELASTICSEARCH_URL: str = "http://localhost:9200"
    ES_USER: str = "elastic"
    ELASTIC_PASSWORD: str = ""

    # JWT
    JWT_SECRET_KEY: str = "change-me-in-production"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # LLM
    LLM_PROVIDER: str = "openai"
    LLM_API_KEY: str = ""
    LLM_MODEL: str = "gpt-4"
    LLM_BASE_URL: Optional[str] = None

    # Embedding
    EMBEDDING_MODEL: str = "BAAI/bge-m3"
    EMBEDDING_DEVICE: str = "cpu"

    # 安全
    ENCRYPTION_KEY: str = "change-me-32-bytes-key-here-!!"

    # 文件上传
    MAX_UPLOAD_SIZE: int = 50 * 1024 * 1024  # 50MB
    ALLOWED_EXTENSIONS: list = ["pdf", "docx", "doc", "xlsx", "xls", "txt", "csv", "png", "jpg", "jpeg"]

    class Config:
        env_file = ".env"
        case_sensitive = True


settings = Settings()