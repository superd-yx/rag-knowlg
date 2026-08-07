FROM node:20-alpine AS base

FROM base AS deps
WORKDIR /app
COPY package.json ./
# 方案 B：在 Linux 容器内动态生成兼容的 lockfile，再 npm install 安装
# 不使用仓库中的 package-lock.json：Windows 生成的 lockfile 缺少 Linux swc 二进制
# 不使用 npm ci：--package-lock-only 生成的 lockfile 可能与依赖树存在 canvas 等传递依赖版本不一致，
# npm ci 严格校验会报错，改用 npm install 容忍并自动解决冲突
RUN npm install --package-lock-only --no-audit --no-fund
RUN npm install --no-audit --no-fund

FROM base AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
# 修复 Windows CRLF 行尾和 BOM：SWC 解析器无法处理 \r\n，会导致 JSX 语法错误
RUN find /app/src -type f \( -name '*.tsx' -o -name '*.ts' \) -print0 | xargs -0 sed -i 's/\r$//; 1s/^\xEF\xBB\xBF//'
# 用 deps 阶段生成的 Linux 兼容 lockfile 覆盖 Windows 版本，避免 Next.js patch-incorrect-lockfile 失败
COPY --from=deps /app/package-lock.json ./package-lock.json
ENV NEXT_TELEMETRY_DISABLED=1
# 显式置空: 让前端使用相对路径 /api/v1, 经 nginx 反代至后端
ENV NEXT_PUBLIC_API_URL=""
RUN npm run build

FROM base AS runner
WORKDIR /app
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1
RUN addgroup --system --gid 1001 nodejs && adduser --system --uid 1001 nextjs
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static
COPY --from=builder --chown=nextjs:nodejs /app/public ./public
USER nextjs
EXPOSE 3000
ENV PORT=3000
ENV HOSTNAME="0.0.0.0"
CMD ["node", "server.js"]
