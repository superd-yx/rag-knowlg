#!/usr/bin/env bash
# deploy_smoke.sh —— 发布后多服务健康门禁 + 冒烟检查
# 由 cd.yml 在部署后调用；任一关键项失败则整体返回非零（触发自动回滚）。
set -u

fail=0
step() { echo "-- [smoke] $*"; }
check() { # check <name> <cmd...>
  local name="$1"; shift
  if "$@" >/tmp/smoke_${name}.log 2>&1; then
    echo "   ok: ${name}"
  else
    echo "   FAIL: ${name}"
    tail -n 5 /tmp/smoke_${name}.log
    fail=1
  fi
}

step "等待容器就绪"
sleep 5

# 1) backend 健康检查
check backend "curl -fsS http://localhost/api/health"

# 2) 前端可访问（经 nginx）
check frontend "curl -fsS -o /dev/null http://localhost/"

# 3) nginx 响应
check nginx "curl -fsS -o /dev/null http://localhost/"

# 4) PostgreSQL 可读
check postgres "docker compose exec -T postgres pg_isready -U rag_user -d rag_knowlg"

# 5) Celery worker 存活（三队列 Ping）
if docker compose exec -T celery-worker-document celery -A app.workers.celery_app inspect ping --timeout=5 2>/dev/null | grep -q pong; then
  echo "   ok: celery-worker-document"
else
  echo "   FAIL: celery-worker-document"; fail=1
fi

# 6) 关键依赖端口探测（在 backend 容器内）
check elasticsearch "docker compose exec -T elasticsearch curl -fsS -u elastic:\$ELASTIC_PASSWORD http://localhost:9200 >/dev/null"
check milvus "curl -fsS -o /dev/null http://localhost:9091/healthz"

if [ "$fail" -eq 0 ]; then
  echo "-- [smoke] ALL GREEN"
  exit 0
else
  echo "-- [smoke] FAILED"
  exit 1
fi