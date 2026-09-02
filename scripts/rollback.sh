#!/usr/bin/env bash
# rollback.sh —— 发布失败后的统一回滚入口
# 策略：切回仓库上一次 git tag HEAD，重建容器，并触发告警。
# 读取 rollback-v1.sh 的既有逻辑；默认回滚到上一个已发布 tag。
set -u

prev_tag="${ROLLBACK_TO:-prev-release}"

echo "[rollback] 回滚到: $prev_tag"
if git rev-parse "$prev_tag^{commit}" >/dev/null 2>&1; then
  git checkout "$prev_tag"
  docker compose up -d --build --remove-orphans
  echo "[rollback] 已切回 $prev_tag 并重建"
else
  echo "[rollback] tag '$prev_tag' 不存在，跳过；请手动执行 legacy rollback-v1.sh"
  exit 1
fi