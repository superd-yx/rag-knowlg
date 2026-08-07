FROM python:3.11-slim

WORKDIR /app

# 切换为国内镜像源加速构建 (debian trixie + pip 阿里云)
RUN sed -i 's|deb.debian.org|mirrors.aliyun.com|g; s|security.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list.d/debian.sources 2>/dev/null \
    || sed -i 's|deb.debian.org|mirrors.aliyun.com|g; s|security.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list 2>/dev/null \
    || true

# 安装系统依赖（curl 用于 healthcheck，build-essential 用于编译 Python 扩展，
# fonts-wqy-zenhei 提供 TrueType 中文字体（reportlab 不支持 NotoCJK 的 PostScript 轮廓））
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    fonts-wqy-zenhei \
    && rm -rf /var/lib/apt/lists/*

# pip 全局使用清华镜像 (对大文件如 torch 更稳定) + 重试配置
RUN pip config set global.index-url https://pypi.tuna.tsinghua.edu.cn/simple/ \
    && pip config set global.trusted-host pypi.tuna.tsinghua.edu.cn \
    && pip config set global.retries 5 \
    && pip config set global.timeout 120

# 创建非 root 用户
RUN groupadd --system --gid 1001 appgroup \
    && useradd --system --uid 1001 --gid appgroup --create-home --home-dir /home/appuser appuser

# 复制依赖文件并安装
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 安装 postgresql-client（提供 pg_dump，用于数据库备份）
# 独立 RUN 层：避免改动上层 apt 层导致 pip 大依赖缓存失效
RUN apt-get update && apt-get install -y --no-install-recommends \
    postgresql-client \
    && rm -rf /var/lib/apt/lists/*

# 可选：安装开发依赖（pytest 等），供 celery-worker 运行测试用例使用
# 用法：docker compose build --build-arg INSTALL_DEV=true celery-worker
ARG INSTALL_DEV=false
COPY requirements-dev.txt ./
RUN if [ "$INSTALL_DEV" = "true" ]; then \
        pip install --no-cache-dir -r requirements-dev.txt; \
    fi

# 复制应用代码
COPY . .

# 创建日志与数据目录并设置属主
RUN mkdir -p logs data/avatars && chown -R appuser:appgroup /app

# 切换非 root 用户
USER appuser

EXPOSE 8000

# 健康检查（S-相关：生产就绪探针）
HEALTHCHECK --interval=30s --timeout=10s --start-period=40s --retries=3 \
    CMD curl -f http://localhost:8000/api/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "2"]
