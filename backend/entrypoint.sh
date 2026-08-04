#!/bin/sh
# 后端生产启动入口 (S-2 密钥校验 + Alembic 迁移 + uvicorn)
# 由 docker-compose entrypoint 调用，运行于 /app，身份 appuser
# POSIX sh 兼容 (无 bashism)，适用于 python:3.11-slim 的 /bin/sh (dash)
#
# 说明: 种子数据 (scripts/seed_data.py) 不在此执行，因为该脚本位于仓库根
# scripts/ 目录，而 backend Dockerfile 仅 COPY backend/ 内容到 /app。
# 种子数据请通过一次性任务执行:
#   docker compose run --rm backend python /app/scripts/seed_data.py
# (需将 scripts/seed_data.py 复制到 backend/scripts/ 后再构建镜像，
#  或挂载到容器中执行。)

set -e

echo "[entrypoint] 等待 PostgreSQL 就绪..."
# 通过解析 DATABASE_URL 获取 host/port，使用 socket 探测端口可连通性
# until 循环的条件命令不受 set -e 影响，可安全返回非零
until python -c "
import socket, os, sys, urllib.parse as up
u = up.urlparse(os.environ.get('DATABASE_URL', ''))
h, p = u.hostname, (u.port or 5432)
s = socket.socket(); s.settimeout(2)
try:
    s.connect((h, p)); s.close()
except Exception:
    sys.exit(1)
" 2>/dev/null; do
  echo "[entrypoint] PostgreSQL 未就绪，5s 后重试..."
  sleep 5
done
echo "[entrypoint] PostgreSQL 已就绪"

# S-2: 密钥校验（迁移前确保合规，失败则退出）
# 使用 python -c 形式调用，不依赖 secrets_check.py 的 __main__ 块
echo "[entrypoint] 执行密钥校验..."
python -c "from app.core.secrets_check import validate_secrets; validate_secrets()"
echo "[entrypoint] 密钥校验通过"

# 数据库迁移（Alembic）
echo "[entrypoint] 执行 Alembic 迁移 upgrade head..."
cd /app
alembic upgrade head
echo "[entrypoint] 迁移完成"

# 初始化 Milvus/ES 索引（幂等，失败不阻断启动）
echo "[entrypoint] 初始化 Milvus/ES 索引..."
python -m app.rag.init_indexes || echo "[entrypoint] init_indexes failed, continuing..."
echo "[entrypoint] 索引初始化步骤完成"

# 启动 uvicorn（替换当前进程，便于接收 SIGTERM 等信号）
# workers=1 避免多 worker 各自加载 embedding/reranker 模型导致 OOM
echo "[entrypoint] 启动 uvicorn..."
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
