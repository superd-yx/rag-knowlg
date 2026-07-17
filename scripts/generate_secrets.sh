#!/usr/bin/env bash
# 生成强随机密钥供 .env 使用 (S-2: 生产密钥强制)
#
# 用法:
#   bash scripts/generate_secrets.sh > .env.secrets     # 生成到 .env.secrets
#   bash scripts/generate_secrets.sh                     # 直接查看输出
#
# Windows 用户说明:
#   本脚本依赖 openssl, Windows 默认无此命令。可选方案:
#   1) 在 WSL 或 Git Bash 中运行本脚本;
#   2) 使用 Docker 容器执行: docker run --rm alpine openssl rand -hex 32
#   3) PowerShell 等价命令生成 32 字节十六进制密钥:
#        [Convert]::ToHexString((1..32 | ForEach-Object { Get-Random -Maximum 256 }))
#      生成 base64 密钥:
#        [Convert]::ToBase64String((1..24 | ForEach-Object { Get-Random -Maximum 256 }))
#
# 注意: 切勿将生成的 .env / .env.secrets 提交到版本库。

set -euo pipefail

JWT_SECRET_KEY=$(openssl rand -hex 32)
ENCRYPTION_KEY=$(openssl rand -hex 32)
DB_PASSWORD=$(openssl rand -base64 24 | tr -d '/+=' | head -c 32)
MINIO_SECRET_KEY=$(openssl rand -base64 24 | tr -d '/+=' | head -c 20)
MINIO_ACCESS_KEY=$(openssl rand -hex 8)
ELASTIC_PASSWORD=$(openssl rand -base64 18 | tr -d '/+=' | head -c 20)

cat <<EOF
# === 由 scripts/generate_secrets.sh 生成 $(date -u +%Y-%m-%dT%H:%M:%SZ) ===
DB_PASSWORD=$DB_PASSWORD
MINIO_ACCESS_KEY=$MINIO_ACCESS_KEY
MINIO_SECRET_KEY=$MINIO_SECRET_KEY
ELASTIC_PASSWORD=$ELASTIC_PASSWORD
JWT_SECRET_KEY=$JWT_SECRET_KEY
ENCRYPTION_KEY=$ENCRYPTION_KEY
CORS_ALLOWED_ORIGINS=http://localhost
# === 请将以上值合并到 .env，并切勿提交 .env 到版本库 ===
EOF
