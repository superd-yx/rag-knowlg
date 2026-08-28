#!/usr/bin/env bash
# ============================================================
# rollback-v1.sh — 一键回滚到 v1 版本
#
# 配套文档：docs/rollback-runbook.md、docs/version-snapshot-20260823.md
# 使用位置：生产机 /opt/rag-knowlg（Linux）
# 基线：v1 功能提交 1f6120b，数据库迁移 0041
#
# 用法：
#   ./rollback-v1.sh status            # 查看当前版本状态
#   ./rollback-v1.sh frontend          # 仅回滚前端镜像（场景一）
#   ./rollback-v1.sh backend           # 回滚后端镜像 + 数据库迁移 0041（场景二）
#   ./rollback-v1.sh full              # 全量回滚：前端+后端+迁移（组合）
#   ./rollback-v1.sh git               # Git revert 全量回滚（场景三，需指定 V1_COMMIT）
#   ./rollback-v1.sh check             # 健康检查 + 版本确认
#
# 环境变量：
#   V1_COMMIT     v1 基线 commit（默认 1f6120b）
#   REGISTRY      镜像仓库地址（默认 docker.io 直用本地镜像）
#   APP_DIR       部署目录（默认 /opt/rag-knowlg）
# ============================================================
set -euo pipefail

V1_COMMIT="${V1_COMMIT:-1f6120b}"
REGISTRY="${REGISTRY:-}"
APP_DIR="${APP_DIR:-/opt/rag-knowlg}"
MIGRATE_V1="0041"

log()  { echo -e "\033[1;34m[rollback]\033[0m $*"; }
warn() { echo -e "\033[1;33m[警告]\033[0m $*"; }
err()  { echo -e "\033[1;31m[错误]\033[0m $*" >&2; exit 1; }

cd "$APP_DIR"

img() { # img <svc> [commit] -> 镜像名[:tag]
  local svc=$1 tag=${2:-latest}
  if [[ -n "$REGISTRY" ]]; then echo "$REGISTRY/rag-knowlg-${svc}:${tag}"; else echo "rag-knowlg-${svc}:${tag}"; fi
}

pull_and_tag() { # pull_and_tag <svc>
  local svc=$1 src
  src=$(img "$svc" "$V1_COMMIT")
  log "拉取 v1 镜像: $src"
  docker pull "$src"
  log "覆盖 latest: rag-knowlg-${svc}:latest"
  docker tag "$src" "rag-knowlg-${svc}:latest"
}

health_check() {
  log "健康检查..."
  curl -fsS http://localhost/api/health >/dev/null 2>&1 || err "后端 /api/health 不可用"
  curl -fsS -o /dev/null -w "首页 HTTP %{http_code}\n" http://localhost/ || err "首页不可用"
  log "✅ 健康检查通过"
}

check_status() {
  log "当前版本状态："
  echo "  - Git HEAD:        $(git log --oneline -1 2>/dev/null || echo 'n/a')"
  echo "  - 迁移版本:        $(docker compose exec -T backend alembic current 2>/dev/null || echo 'n/a')"
  echo "  - frontend 镜像:   $(docker compose images frontend 2>/dev/null | tail -1 | awk '{print $2}' || echo 'n/a')"
  echo "  - backend 镜像:    $(docker compose images backend 2>/dev/null | tail -1 | awk '{print $2}' || echo 'n/a')"
}

rollback_frontend() {
  log "== 场景一：回滚前端镜像到 v1 =="
  pull_and_tag frontend
  docker compose up -d frontend
  sleep 10
  health_check
  log "✅ 前端已回滚到 v1（$V1_COMMIT）"
}

rollback_backend() {
  log "== 场景二：回滚后端 + 数据库迁移 =="
  log "步骤 1/2：数据库迁移 downgrade 到 $MIGRATE_V1"
  docker compose exec -T backend alembic downgrade "$MIGRATE_V1" || warn "downgrade 失败（可能已是 $MIGRATE_V1）"
  docker compose exec -T backend alembic current | grep -q "$MIGRATE_V1" || warn "迁移版本未确认，请手动检查"
  log "步骤 2/2：回滚后端镜像"
  pull_and_tag backend
  docker compose up -d backend celery-worker-analytics
  sleep 15
  health_check
  log "✅ 后端已回滚到 v1（$V1_COMMIT + 迁移 $MIGRATE_V1）"
}

rollback_full() {
  log "== 全量回滚：后端（含迁移）→ 前端 =="
  rollback_backend
  rollback_frontend
  log "✅ 全量回滚完成"
}

rollback_git() {
  log "== 场景三：Git revert 全量回滚 =="
  [[ -n "${V2_COMMIT:-}" ]] || err "Git 回滚需设置 V2_COMMIT（v2 提交号）"
  log "revert $V2_COMMIT 并推送 main（CI 自动部署）"
  git revert "$V2_COMMIT" --no-edit
  git push origin main
  log "已推送，等待 CI 完成部署后执行 ./rollback-v1.sh check 验证"
}

case "${1:-status}" in
  status)   check_status ;;
  frontend) rollback_frontend ;;
  backend)  rollback_backend ;;
  full)     rollback_full ;;
  git)      rollback_git ;;
  check)    health_check ;;
  *) err "未知命令: $1（支持: status/frontend/backend/full/git/check）" ;;
esac
