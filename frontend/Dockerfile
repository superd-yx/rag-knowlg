FROM node:20-alpine AS base

FROM base AS deps
WORKDIR /app
COPY package.json ./
# 不使用 package-lock.json: Windows 生成的 lockfile 缺少 Linux swc 二进制
# npm install 会在容器内生成 Linux 兼容的依赖树
RUN npm install --no-audit --no-fund

FROM base AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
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
