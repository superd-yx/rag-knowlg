# 企业智能助手（RAG-Knowlg）— 完整复现启动指南

> **项目仓库**: https://github.com/superd-yx/rag-knowlg
> **技术栈**: Python FastAPI + Next.js 14 + PostgreSQL + Milvus + ES + Neo4j + Redis + Celery

---

## 一、项目概述

基于 RAG（Retrieval-Augmented Generation）架构的企业级智能知识库对话系统，支持文档解析、向量化存储、混合检索与本地 LLM 推理，提供低延迟、可追溯、权限可控的自然语言知识问答服务，同时支持技能编排、Agent 自动化、审批工作流、运维监控等全链路能力。

### 核心能力

| 能力 | 说明 |
|------|------|
| 智能对话 | SSE 流式问答，首 token 快速返回，多轮对话，附件问答 |
| RAG 检索 | 三路并行混合检索（向量 + 关键词 + 知识图谱） |
| 知识管理 | 文档上传/解析/切片/向量化，QA 对自动生成，版本管理 |
| 技能市场 | 6 个系统预置模板，Jinja2 模板渲染，知识库绑定 |
| Agent 市场 | 模板编排、自动规划、多步骤流式执行、定时调度 |
| 审批工作流 | 多级审批、转审/撤回、自动四项检查 |
| 答案缓存 | 精确缓存 + 语义缓存 + 负缓存，权限隔离 |
| 运维管控 | 监控/告警/事件/备份/CI-CD/审计/链路追踪/自动化测试 |
| 安全合规 | JWT + RBAC（7 角色 × 15 权限码），MFA/SSO/LDAP，字段级加密 |

---

## 二、环境要求

### 2.1 硬件要求

| 组件 | 最低配置 | 推荐配置 |
|------|---------|---------|
| CPU | 4 核 | 8 核 |
| 内存 | 12 GB | 24 GB |
| 磁盘 | 50 GB 可用 | 100 GB SSD |
| GPU（可选） | NVIDIA GPU 4GB+（加速 Ollama 推理） | NVIDIA GPU 8GB+ |

### 2.2 软件要求

| 软件 | 版本 | 说明 |
|------|------|------|
| Docker | 24+ | 容器运行时 |
| Docker Compose | v2.20+ | 容器编排（通常随 Docker 一起安装） |
| Git | 2.30+ | 代码版本管理 |
| Python | 3.11+ | 仅本地开发模式需要 |
| Node.js | 18+ | 仅本地开发模式需要 |

---

## 三、完整部署步骤（Docker 生产模式）

### 3.1 克隆仓库

```bash
git clone https://github.com/superd-yx/rag-knowlg.git
cd rag-knowlg
```

### 3.2 配置环境变量

```bash
# 复制环境变量模板
cp .env.example .env
```

编辑 `.env` 文件，**必须替换以下所有 `[必填-生产必须替换]` 项**：

| 变量 | 说明 | 生成命令 |
|------|------|---------|
| `DB_PASSWORD` | PostgreSQL 数据库密码 | `openssl rand -base64 24` |
| `DATABASE_URL` | 需将 `please-replace-with-strong-db-password` 替换为上述密码 | — |
| `JWT_SECRET_KEY` | JWT 签名密钥（≥32 字节） | `openssl rand -hex 32`（生成 64 位 hex） |
| `ENCRYPTION_KEY` | 字段级加密密钥（≥32 字节） | `openssl rand -hex 32`（生成 64 位 hex） |
| `ELASTIC_PASSWORD` | Elasticsearch 密码 | `openssl rand -base64 24` |
| `MINIO_SECRET_KEY` | MinIO 密码 | `openssl rand -hex 16` |
| `NEO4J_PASSWORD` | Neo4j 密码 | `openssl rand -base64 24`（或手动设置） |
| `LLM_API_KEY` | LLM API Key（使用 Ollama 时填 `ollama`） | — |

其他可选配置项：

```env
# LLM 配置（使用 Ollama 本地推理）
LLM_PROVIDER=openai
LLM_API_KEY=ollama
LLM_MODEL=qwen2.5:1.5b-instruct-q4_K_M
LLM_BASE_URL=

# Embedding 模型
EMBEDDING_MODEL=BAAI/bge-m3
EMBEDDING_DEVICE=cpu

# 应用配置
APP_NAME=企业知识库Agent
DEBUG=false
LOG_LEVEL=INFO
CORS_ALLOWED_ORIGINS=http://localhost

# 登录安全策略
LOGIN_MAX_FAILURES=5
LOGIN_LOCK_MINUTES=15
PASSWORD_MIN_LENGTH=8

# 速率限制
RATE_LIMIT_GLOBAL=100
RATE_LIMIT_LOGIN=10

# 监控告警邮件（可选，不影响启动）
SMTP_HOST=smtp.example.com:587
SMTP_USER=alertmanager@example.com
SMTP_PASSWORD=your-smtp-password
SMTP_FROM=alertmanager@example.com
ALERT_EMAIL_TO=ops@example.com
GRAFANA_ADMIN_PASSWORD=admin
```

### 3.3 NEO4J 密码说明

`docker-compose.yml` 中 Neo4j 的默认密码硬编码为 `rag_knowlg_2026`：

```yaml
neo4j:
  environment:
    - NEO4J_AUTH=neo4j/rag_knowlg_2026
```

如需修改，需同时更新 `docker-compose.yml` 中 `neo4j` 服务的 `NEO4J_AUTH` 以及 `backend` 和 `celery-worker-document` 服务的 `NEO4J_PASSWORD` 环境变量。

### 3.4 GPU 推理配置（可选）

`docker-compose.yml` 中 Ollama 服务默认启用了 GPU 推理：

```yaml
ollama:
  deploy:
    resources:
      reservations:
        devices:
          - driver: nvidia
            count: 1
            capabilities: [gpu]
```

- **有 NVIDIA GPU**：确保已安装 [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html)
- **无 NVIDIA GPU**：将 `ollama` 服务的 `deploy` 块整个注释掉，退化为 CPU 推理

### 3.5 启动全部服务

```bash
# 启动全部服务（15+ 容器）
docker compose up -d

# 查看启动日志
docker compose logs -f
```

首次启动需要拉取以下 Docker 镜像，可能耗时较长（取决于网络环境）：

| 镜像 | 大小 |
|------|------|
| `pgvector/pgvector:pg16` | ~400 MB |
| `redis:7-alpine` | ~30 MB |
| `quay.io/coreos/etcd:v3.5.5` | ~60 MB |
| `minio/minio:latest` | ~150 MB |
| `milvusdb/milvus:v2.4.0` | ~2 GB |
| `neo4j:5.20-community` | ~600 MB |
| `ollama/ollama:latest` | ~2 GB |
| `prom/prometheus:v2.54.1` | ~200 MB |
| `grafana/grafana:11.3.0` | ~400 MB |
| `prom/alertmanager:v0.27.0` | ~60 MB |
| `prom/node-exporter:v1.8.2` | ~30 MB |
| `prometheuscommunity/postgres-exporter:v0.15.0` | ~30 MB |
| `oliver006/redis_exporter:v1.66.0` | ~30 MB |
| 后端镜像（需构建） | ~2 GB（含 Python 依赖 + 模型） |
| 前端镜像（需构建） | ~500 MB |

并使用国内镜像源拉取 AI 模型：

| 模型 | 位置 | 大小 |
|------|------|------|
| `qwen2.5:1.5b-instruct-q4_K_M` | Ollama 自动拉取 | ~1 GB |
| `BAAI/bge-m3` | HuggingFace 自动下载 | ~2.2 GB |
| `BAAI/bge-reranker-base` | HuggingFace 自动下载 | ~1.1 GB |

> 国内网络环境可在 `.env` 中设置 `HF_ENDPOINT=https://hf-mirror.com` 使用 HuggingFace 镜像。

### 3.6 初始化种子数据

```bash
# 种子数据脚本在仓库根目录 scripts/ 下，需在容器内执行
docker compose exec backend python /app/scripts/seed_data.py
```

预设 5 条企业知识条目：
1. CNC 数控机床日常维护规程
2. SMT 贴片机操作规范
3. 注塑成型工艺参数标准
4. 设备故障诊断与维修流程
5. 企业安全生产规范

### 3.7 访问服务

| 服务 | 地址 | 说明 |
|------|------|------|
| 前端页面 | http://localhost | 主应用入口 |
| 后端 API | http://localhost/api/docs | FastAPI Swagger 文档 |
| Grafana | http://localhost/grafana/ | 监控仪表盘（默认 admin/admin） |
| Alertmanager | http://localhost/alertmanager/ | 告警管理 |

### 3.8 默认账号

| 角色 | 用户名 | 密码 |
|------|--------|------|
| 超级管理员 | admin | admin123 |

---

## 四、启动流程详解

### 4.1 服务依赖顺序

```
nginx (80)
  ├── frontend (Next.js :3000)
  └── backend (FastAPI :8000)
       ├── postgres (PostgreSQL 16 + pgvector)
       ├── redis (Redis 7)
       ├── milvus (Milvus 2.4)
       │    ├── etcd (etcd 3.5)
       │    └── minio (MinIO)
       ├── elasticsearch (ES 8.12 + ik 分词)
       ├── ollama (Ollama + Qwen2.5-1.5B)
       └── neo4j (Neo4j 5.20 + APOC)
```

### 4.2 后端启动入口（entrypoint.sh）

后端容器启动时自动执行以下步骤：

1. **等待 PostgreSQL 就绪**：通过 socket 探测端口可达性
2. **密钥校验**：调用 `app.core.secrets_check.validate_secrets()` 检查所有必填密钥是否已替换
3. **Alembic 迁移**：执行 `alembic upgrade head`，自动创建/更新全部 35 个数据库迁移版本
4. **初始化索引**：调用 `app.rag.init_indexes` 初始化 Milvus 和 ES 索引（幂等，失败不阻塞启动）
5. **启动 uvicorn**：`uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1`（单 worker 避免多进程加载模型 OOM）

### 4.3 Docker Compose 服务一览

| 服务名 | 容器数 | 内存限制 | 说明 |
|--------|--------|---------|------|
| `postgres` | 1 | 512m | 主数据库（pgvector） |
| `redis` | 1 | 128m | 缓存 + Celery Broker |
| `etcd` | 1 | 256m | Milvus 元数据存储 |
| `minio` | 1 | 256m | 对象存储 |
| `milvus` | 1 | 1.2g | 向量数据库 |
| `elasticsearch` | 1 | 768m | 关键字搜索引擎 |
| `ollama` | 1 | 4g | 本地 LLM 推理 |
| `neo4j` | 1 | 1g | 知识图谱 |
| `backend` | 1 | 2g | FastAPI 应用 |
| `celery-worker-document` | 1 | 2g | 文档解析队列 |
| `celery-worker-embedding` | 1 | 2g | 向量化队列 |
| `celery-worker-analytics` | 1 | 1g | 数据分析队列 |
| `celery-beat` | 1 | 512m | 定时任务调度 |
| `frontend` | 1 | 512m | Next.js 前端 |
| `nginx` | 1 | 64m | 反向代理 |
| `prometheus` | 1 | — | 监控指标采集 |
| `grafana` | 1 | — | 可视化仪表盘 |
| `alertmanager` | 1 | — | 告警管理 |
| `node-exporter` | 1 | — | 主机指标 |
| `postgres-exporter` | 1 | 128m | PG 指标 |
| `redis-exporter` | 1 | 64m | Redis 指标 |

---

## 五、服务间通信

### 5.1 网络拓扑

所有服务运行在 Docker 内部网络中，**仅 nginx 暴露宿主 80 端口**。

```
用户浏览器
    │
    ▼
Nginx (80)  ←── 唯一对外暴露端口
    │
    ├── /api/* ──────────→ backend:8000 (FastAPI)
    │                         ├── postgres:5432
    │                         ├── redis:6379
    │                         ├── milvus:19530
    │                         ├── elasticsearch:9200
    │                         ├── ollama:11434
    │                         └── neo4j:7687
    │
    ├── /grafana/* ───────→ grafana:3000
    │
    ├── /alertmanager/* ───→ alertmanager:9093
    │
    └── /* ───────────────→ frontend:3000 (Next.js)
```

### 5.2 Celery 任务队列

| 队列名 | Worker | 任务类型 | 并发数 |
|--------|--------|---------|-------|
| `document` | celery-worker-document | 文档解析、QA 生成、图谱构建 | 4 |
| `embedding` | celery-worker-embedding | 向量化（BGE-M3） | 1 |
| `analytics` | celery-worker-analytics | 数据分析、备份、审计 | 1 |

### 5.3 定时任务（Celery Beat）

| 任务 | 频率 | 说明 |
|------|------|------|
| 热门问题刷新 | 每小时 | 自动计算热门问题排名 |
| 审批超时检查 | 每分钟 | 检查超时未处理的审批请求 |
| Agent 定时调度 | 按配置 | 执行定时 Agent 任务 |
| 审计异常检测 | 每 5 分钟 | 检测异常行为 |
| 合规报表生成 | 每日 | 生成日/周/月合规报表 |
| 数据备份 | 每日 | PostgreSQL + MinIO 备份 |

---

## 六、数据存储

### 6.1 持久化数据卷

| 卷名 | 挂载点 | 用途 |
|------|--------|------|
| `postgres_data` | `/var/lib/postgresql/data` | 主数据库数据 |
| `redis_data` | `/data` | Redis 持久化 |
| `etcd_data` | `/etcd` | etcd 数据 |
| `minio_data` | `/data` | 对象存储数据 |
| `milvus_data` | `/var/lib/milvus` | 向量数据 |
| `es_data` | `/usr/share/elasticsearch/data` | ES 索引数据 |
| `ollama_data` | `/root/.ollama` | LLM 模型数据 |
| `neo4j_data` | `/data` | 知识图谱数据 |
| `hf_cache` | `/data/hf_cache` | HuggingFace 模型缓存 |
| `prometheus_data` | `/prometheus` | 监控数据（30 天保留） |
| `grafana_data` | `/var/lib/grafana` | Grafana 数据 |
| `alertmanager_data` | `/alertmanager` | 告警数据 |

### 6.2 本地挂载目录（宿主机）

| 宿主机路径 | 容器路径 | 用途 |
|-----------|---------|------|
| `./backend/data/uploads` | `/app/data/uploads` | 上传文件持久化 |
| `./backend/backups` | `/app/backups` | 数据库备份文件 |
| `/var/run/docker.sock` | `/var/run/docker.sock:ro` | 容器健康状态查询（只读） |

---

## 七、Docker 镜像构建

### 7.1 后端镜像（backend/Dockerfile）

- **基础镜像**: `python:3.11-slim`
- **系统依赖**: `build-essential`, `curl`, `fonts-wqy-zenhei`, `postgresql-client`
- **pip 镜像**: 清华镜像源（`pypi.tuna.tsinghua.edu.cn`）
- **apt 镜像**: 阿里云镜像源（`mirrors.aliyun.com`）
- **用户**: 非 root 用户 `appuser`（uid=1001）
- **健康检查**: `curl -f http://localhost:8000/api/health`
- **构建参数**: `INSTALL_DEV=false`（设为 `true` 安装 pytest 等开发依赖，供 celery-worker 运行测试用例）

### 7.2 前端镜像（frontend/Dockerfile）

- **基础镜像**: `node:20-alpine`
- **构建输出**: `output: 'standalone'`（Next.js 独立构建）
- **用户**: 非 root 用户 `nextjs`（uid=1001）
- **环境变量**: `NEXT_PUBLIC_API_URL=""`（空字符串，通过 nginx 反代访问后端）

### 7.3 ES 镜像（elasticsearch/Dockerfile）

- 在官方 ES 8.12 镜像上安装 `ik` 中文分词插件

### 7.4 Nginx 镜像（nginx/Dockerfile）

- 基于 `nginx:alpine`，使用自定义 `nginx.conf` 配置

---

## 八、Nginx 路由规则

| 路径 | 目标 | 说明 |
|------|------|------|
| `/` | `frontend:3000` | 前端页面（HTML 不缓存） |
| `/_next/static/` | `frontend:3000` | 静态资源（长缓存 1 年） |
| `/api/` | `backend:8000` | 后端 REST API |
| `/api/v1/chat/sessions/{id}/messages` | `backend:8000` | SSE 流式（禁用缓冲，超时 1h） |
| `/grafana/` | `grafana:3000` | Grafana 监控面板 |
| `/alertmanager/` | `alertmanager:9093` | Alertmanager 告警管理 |

所有请求体大小限制为 50MB，使用运行时 DNS 解析（`resolver 127.0.0.11`）避免容器重启后 502 错误。

---

## 九、后端关键配置

### 9.1 配置来源

所有配置通过环境变量注入，由 `backend/app/core/config.py`（Pydantic Settings）管理，200+ 配置项。

### 9.2 关键配置项

| 类别 | 变量 | 默认值 | 说明 |
|------|------|--------|------|
| 数据库 | `DATABASE_URL` | — | PostgreSQL async 连接串 |
| 缓存 | `REDIS_URL` | `redis://redis:6379/0` | Redis 连接 |
| 向量库 | `MILVUS_HOST` | `milvus` | Milvus 主机名 |
| 对象存储 | `MINIO_ENDPOINT` | `minio:9000` | MinIO 端点 |
| 搜索引擎 | `ELASTICSEARCH_URL` | — | ES 连接串（含密码） |
| 知识图谱 | `NEO4J_URI` | `bolt://neo4j:7687` | Neo4j 连接 |
| LLM | `LLM_BASE_URL` | `http://ollama:11434/v1` | Ollama API 地址 |
| 安全 | `JWT_SECRET_KEY` | — | JWT 签名密钥 |
| 加密 | `ENCRYPTION_KEY` | — | AES-256-GCM 密钥 |
| 调试 | `DEBUG` | `false` | 调试模式 |
| 日志 | `LOG_LEVEL` | `INFO` | 日志级别 |

### 9.3 RAG 引擎配置

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `RAG_ENABLE_GRAPH` | `true` | 启用知识图谱检索 |
| `RAG_GRAPH_TOP_K` | `5` | 图谱检索返回条数 |
| `EMBEDDING_MODEL` | `BAAI/bge-m3` | Embedding 模型 |
| `EMBEDDING_DEVICE` | `cpu` | 嵌入推理设备 |
| `HF_ENDPOINT` | `https://hf-mirror.com` | HuggingFace 镜像 |

---

## 十、前端配置

### 10.1 依赖

| 运行时依赖 | 版本 | 用途 |
|-----------|------|------|
| `next` | ^14.2.0 | React 框架 |
| `react` / `react-dom` | ^18.3.0 | UI 库 |
| `antd` | ^5.20.0 | 组件库 |
| `@ant-design/icons` | ^5.4.0 | 图标库 |
| `@ant-design/charts` | ^2.1.0 | 图表组件 |
| `axios` | ^1.7.0 | HTTP 客户端 |
| `zustand` | ^4.5.0 | 状态管理 |
| `react-markdown` | ^9.0.0 | Markdown 渲染 |
| `reactflow` | ^11.11.0 | 流程图编辑器 |
| `dayjs` | ^1.11.0 | 日期处理 |
| `xlsx` | ^0.18.5 | Excel 处理 |
| `react-pdf` | ^9.1.0 | PDF 预览 |
| `docx-preview` | ^0.3.0 | DOCX 预览 |

### 10.2 页面路由

| 路径 | 页面 | 说明 |
|------|------|------|
| `/chat` | 智能对话 | SSE 流式问答 |
| `/knowledge` | 知识管理 | 文档 CRUD、版本管理、QA 对 |
| `/skill-market` | 技能市场 | 技能模板编排与执行 |
| `/agent-market` | Agent 市场 | Agent 模板编排与执行 |
| `/approval` | 审批工作台 | 审批请求处理 |
| `/analytics` | 数据看板 | 使用统计与趋势 |
| `/admin` | 系统管理 | 租户、角色、配置管理 |
| `/security` | 安全中心 | MFA 绑定、安全设置 |
| `/ops` | 运维管控 | 9 个子页面（监控/告警/审计/备份/部署/链路追踪等） |
| `/settings` | 个人设置 | 用户信息修改 |
| `/profile` | 个人中心 | 个人主页 |
| `/login` | 登录 | 账号密码/SSO 登录 |
| `/register` | 注册 | 新用户注册 |

---

## 十一、前端 UI 风格说明

### 11.1 整体视觉风格

企业智能助手采用了 **企业级 B 端管理后台** 的视觉语言，定位为专业、克制、高效。

- **基调**：以蓝白灰为主色调，避免多余装饰元素，视觉重心放在信息内容本身
- **布局**：经典的三分结构（左侧暗色侧边导航 + 白色顶部栏 + 白色圆角内容区）
- **色彩**：亮蓝色 `#1677ff` 作为品牌主色贯穿全站，与 Ant Design 生态高度统一
- **组件**：大量使用 Ant Design 标准组件（Table、Card、Form、Modal、Drawer、Tabs、Tag、Upload、Alert），保持一致的交互模式
- **交互**：强调流畅性和状态保持——聊天输入上下文跨页面切换不丢失、流式渲染通过 RAF 节流优化、会话置顶/引用/反馈等细节

### 11.2 颜色方案

| 颜色角色 | 色值 | 用途 |
|---------|------|------|
| 品牌主色（Primary） | `#1677ff` | 全局按钮、链接、选中态、用户气泡底色 |
| 主色 Hover | `#4096ff` | 按钮悬停态 |
| 主色 Active | `#0958d9` | 按钮按下态 |
| 主色浅底 | `#E6F4FF` | 选中条目背景、参考来源 chip、知识管理菜单选中 |
| 主色弱描边 | `#91CAFF` | chip 边框 |
| 危险红 | `#FF4040` | 删除操作、停止生成、点踩激活 |
| 危险浅底 | `#FEF0F0` | 危险确认弹窗背景 |
| 用户气泡 | `#1677ff` 底 + 白色文字 | 用户消息右对齐气泡 |
| 助手气泡 | `#FFFFFF` 底 + `#E6EBF1` 边框 | 助手消息左对齐气泡 |
| 会话侧栏背景 | `#F5F6F8` | 左侧会话列表 |
| 侧栏边框 | `#E6EBF1` | 分割线 |
| 主文本 | `#1F2329` | 正文 |
| 次要文本 | `#66707A` | 辅助说明 |
| 三级文本 | `#9AA4AF` | 时间戳等次要信息 |
| 分割线 | `#EFF2F5` | 消息分隔、日期分隔条 |
| 登录页背景 | `linear-gradient(135deg, #667eea 0%, #764ba2 100%)` | 紫蓝色渐变，与主站蓝白风格形成视觉区隔 |

### 11.3 布局结构

**仪表盘布局（DashboardLayout）**：

- **左侧固定暗色侧边栏 (Sider)**：`theme="dark"`，宽 300px，可折叠收起。顶部显示品牌名"企业智能助手"（折叠时显示"RAG"）
- **顶部导航栏 (Header)**：白色背景，左侧为折叠按钮，右侧依次为全局搜索、通知中心、用户头像+名称下拉菜单
- **内容区 (Content)**：`margin: 24px` + `padding: 24px`，白色圆角卡片容器（`borderRadius: 8`），内部嵌套子页面内容
- 整体高度 `minHeight: 100vh`，聊天页通过 `calc(100vh - 160px)` 精确计算可用高度

**侧边栏导航菜单**（8 个一级导航项）：

| 菜单项 | 图标 | 路由 |
|--------|------|------|
| 智能对话 | `MessageOutlined` | `/chat` |
| 知识管理 | `BookOutlined` | `/knowledge` |
| 技能市场 | `AppstoreOutlined` | `/skill-market` |
| Agent 市场 | `RobotOutlined` | `/agent-market` |
| 审批工作台 | `AuditOutlined` | `/approval` |
| 数据看板 | `DashboardOutlined` | `/analytics` |
| 系统管理 | `SettingOutlined` | `/admin` |
| 运维管控 | `ControlOutlined` | `/ops` |

**登录页布局**：全屏居中，`minHeight: 100vh`，flex 居中，登录卡片宽度 420px，带阴影 `box-shadow: 0 8px 24px rgba(0,0,0,0.15)`，背景为紫蓝色渐变。

### 11.4 聊天页面独特设计

聊天页面是系统最核心的交互界面，采用**左侧会话列表 + 右侧聊天区**的双栏布局：

- **会话列表**：浅灰底色（`#F5F6F8`），宽 300px，条目 hover 浮现操作菜单（置顶、重命名、删除）
- **消息气泡**：用户消息右对齐（蓝底 `#1677ff` + 白色文字），助手消息左对齐（白底 + `#E6EBF1` 描边）
- **助手消息头部**：带机器人头像图标 + 名称 + 时间戳
- **参考来源**：以 chip 标签形式展示（浅蓝底 `#E6F4FF` + 主色文本 `#1677ff`）
- **日期分隔条**：跨天消息插入日期分隔（今天 HH:mm / 昨天 HH:mm / 具体日期）
- **流式加载**：三段跳动点动画，实时 token 渲染
- **输入区**：多行文本输入 + 附件上传 + 技能/知识/Agent 选择器组合，支持 Popover 弹出选择面板
- **引用消息**：输入区上方显示引用条，蓝边 + 浅蓝底，可点击 X 取消引用
- **空状态**：无活跃会话时显示机器人图标 + 欢迎语 + 热门问题列表 + 输入区

### 11.5 组件样式特点

- **全局圆角**：`borderRadius: 6`（全局），聊天模块内 `borderRadius: 8`
- **全站亮色主题**：使用 `theme.defaultAlgorithm`，无暗色模式切换
- **密级 Tag 颜色映射**：`secret` → 红色，`confidential` → 橙色，`public` → 绿色，`internal` → 蓝色
- **表格操作列**：文字按钮模式（管理、编辑、删除），避免视觉杂乱
- **上传弹窗**：使用 `Upload.Dragger` 拖拽上传区域，带图标和提示文字
- **状态提示**：使用 `Alert` 组件（警告/成功/错误），带图标和描述
- **大尺寸表单**：登录页使用 `size="large"` 大尺寸输入框，前缀图标装饰
- **上下文保持**：聊天输入区状态（输入内容、附件、技能选择等）通过全局 Zustand store 管理，切换菜单后不丢失

### 11.6 技术实现细节

- **SSE 流式渲染**：通过 `fetch` + `ReadableStream` 读取 SSE 事件流，配合 `requestAnimationFrame` 节流优化渲染性能（~60fps），避免高频 token 更新导致卡顿
- **AbortController 中断机制**：切换/删除会话时取消未完成的请求，防止 stale 状态写入
- **会话置顶**：通过 `localStorage` 持久化，纯前端功能，无需后端字段
- **主题常量集中管理**：聊天模块所有颜色定义在 `CHAT_THEME` 常量对象中，禁止在组件中散写 hex 值

---

## 十二、本地开发模式（无 Docker）

### 12.1 启动外部依赖

需要本地启动以下服务（可通过 Docker 单独启动，或使用已存在的实例）：

```bash
# 使用 Docker 启动外部依赖
docker run -d --name rag-postgres -p 5432:5432 \
  -e POSTGRES_DB=rag_knowlg -e POSTGRES_USER=rag_user -e POSTGRES_PASSWORD=rag_pass \
  pgvector/pgvector:pg16

docker run -d --name rag-redis -p 6379:6379 redis:7-alpine

# 其他服务（Milvus、ES、Neo4j、MinIO 等）按需启动
```

### 12.2 后端启动

```bash
# 1. 配置环境变量（使用 SQLite 简化开发）
# DATABASE_URL=sqlite+aiosqlite:///./data/rag_knowlg.db

# 2. 安装后端依赖
cd backend
pip install -r requirements.txt
pip install bcrypt==4.2.1

# 3. 数据库迁移
alembic upgrade head

# 4. 初始化种子数据
cd ..
python scripts/seed_data.py

# 5. 启动后端
cd backend
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

### 12.3 前端启动

```bash
cd frontend
npm install
npm run dev
```

### 12.4 测试运行

```bash
# 后端单元测试
cd backend
pytest tests/unit/ -v

# 后端集成测试
pytest tests/integration/ -v

# 后端基准测试
pytest tests/benchmark/ -v

# 前端测试
cd frontend
npm test
```

---

## 十三、后端依赖清单

### 13.1 Python 包（requirements.txt）

| 类别 | 依赖 | 版本 |
|------|------|------|
| Web 框架 | `fastapi`, `uvicorn[standard]`, `python-multipart` | 0.115.0 / 0.30.0 / 0.0.9 |
| 数据库 ORM | `sqlalchemy[asyncio]`, `asyncpg`, `aiosqlite`, `alembic` | 2.0.35 / 0.29.0 / 0.20.0 / 1.13.0 |
| 向量存储 | `pgvector` | 0.3.6 |
| 缓存/消息 | `redis`, `celery` | 5.0.0 / 5.4.0 |
| 向量数据库 | `pymilvus` | 2.4.0 |
| 对象存储 | `minio` | 7.2.0 |
| 搜索引擎 | `elasticsearch` | 8.14.0 |
| 知识图谱 | `neo4j` | 5.20.0 |
| 中文分词 | `jieba` | 0.42.1 |
| 认证 | `python-jose[cryptography]`, `passlib[bcrypt]`, `bcrypt` | 3.3.0 / 1.7.4 / 4.0.1 |
| MFA | `pyotp`, `qrcode[pil]` | 2.9.0 / 7.4.2 |
| LDAP | `ldap3` | 2.9.1 |
| 加密 | `cryptography` | >=42.0.0 |
| 数据验证 | `pydantic`, `pydantic-settings` | 2.9.0 / 2.5.0 |
| AI/RAG | `langchain`, `langchain-openai`, `langchain-community`, `sentence-transformers`, `transformers` | 0.3.0 / 0.2.0 / 0.3.0 / 3.0.0 / 4.44.0 |
| 文档处理 | `pymupdf`, `python-docx`, `openpyxl`, `python-pptx`, `Pillow`, `reportlab` | 1.24.0 / 1.1.0 / 3.1.0 / 0.6.23 / 10.4.0 / 4.2.5 |
| 异步 HTTP | `httpx`, `aiofiles` | 0.27.0 / 24.1.0 |
| Docker 运维 | `aiodocker` | 0.23.0 |
| 工具 | `python-dotenv`, `loguru`, `tenacity`, `transitions` | 1.0.0 / 0.7.0 / >=8.1.0 / 0.9.0 |
| 监控 | `prometheus-fastapi-instrumentator`, `prometheus-client` | 7.0.0 / 0.21.1 |

### 13.2 重要注意事项

- **bcrypt 版本锁定**: 必须使用 `bcrypt==4.0.1`，`passlib 1.7.4` 与 `bcrypt>=4.1` 不兼容（`detect_wrap_bug` 自检 `ValueError`）
- **SSO（pysaml2）**: 在 Windows 上依赖 `xmlsec1` 原生库，安装困难。代码中对 `pysaml2` 做了 lazy import + 友好降级，未安装时 SSO 接口返回 503
- **单 worker 模式**: 后端 `entrypoint.sh` 使用 `--workers 1`，避免多进程各自加载 embedding/reranker 模型导致 OOM

---

## 十四、AI 模型说明

### 14.1 LLM 模型

| 属性 | 值 |
|------|-----|
| 模型 | Qwen2.5-1.5B-Instruct |
| 量化 | Q4_K_M |
| 部署方式 | Ollama |
| 推理设备 | GPU 优先（NVIDIA），CPU 降级 |
| 并发控制 | 3 并发 stream（意图分类 + 主生成 + 多文档技能并行） |
| 模型常驻 | `OLLAMA_KEEP_ALIVE=24h`，避免冷启动 |
| 内存需求 | 4GB（GPU）/ 8GB（CPU） |

### 14.2 Embedding 模型

| 属性 | 值 |
|------|-----|
| 模型 | BAAI/bge-m3 |
| 向量维度 | 1024 |
| 推理设备 | CPU |
| 批量处理 | 分批向量化，防 OOM |
| 来源 | HuggingFace（`HF_ENDPOINT=https://hf-mirror.com`） |
| 缓存目录 | `TRANSFORMERS_CACHE=/data/hf_cache` |

### 14.3 Reranker 模型

| 属性 | 值 |
|------|-----|
| 模型 | BAAI/bge-reranker-base |
| 类型 | CrossEncoder |
| 推理设备 | CPU |
| 降级策略 | 加载失败时降级为关键词匹配 |

---

## 十五、数据库迁移

项目使用 Alembic 管理数据库迁移，共 35 个迁移版本，涵盖：

| 版本范围 | 说明 |
|---------|------|
| 0001 | 初始 Schema（tenant/user/knowledge/chat/approval 核心表） |
| 0002-0004 | 知识版本、QA 审批关联、级联删除 |
| 0005-0007 | 审批工作流增强、对话性能指标 |
| 0008-0011 | 语义缓存、HNSW 索引、租户缓存阈值 |
| 0012-0016 | 运维控制台、审计增强、权限/链路追踪 |
| 0017-0020 | 测试用例、对话附件、合规审计、热门问题 |
| 0021-0025 | 技能市场、Agent 市场、评分系统 |
| 0026-0031 | 向量哈希一致性、Agent 调度、审批增强、收藏、版本 |
| 0032-0035 | 事件/监控面板、部门、备份记录 |

迁移自动执行：后端容器启动时由 `entrypoint.sh` 调用 `alembic upgrade head`。

---

## 十六、监控与可观测性

### 16.1 Prometheus 指标

- 后端通过 `prometheus-fastapi-instrumentator` 自动暴露指标
- 自定义指标：`rag_retrieval_duration`, `rag_llm_duration`, `rag_cache_hit` 等
- 数据保留：30 天

### 16.2 Grafana 预置看板（6 个）

| 看板文件 | 说明 |
|---------|------|
| `api-overview.json` | API 概览（请求量、延迟、错误率） |
| `cache-performance.json` | 缓存性能（命中率、延迟） |
| `postgres-overview.json` | PostgreSQL 监控 |
| `redis-overview.json` | Redis 监控 |
| `resource-usage.json` | 资源使用（CPU、内存、磁盘） |
| `ttft-analysis.json` | 首 token 时间分析 |

### 16.3 链路追踪（13 节点）

```
会话校验 → 意图识别 → 缓存查询 → 查询改写 → Embedding
→ Milvus 检索 → ES 检索 → Neo4j 检索 → RRF 融合
→ Reranker 重排 → RAG 汇总 → LLM 生成 → 持久化
```

---

## 十七、安全设计

### 17.1 认证体系

- JWT 双令牌（Access Token 30 分钟 + Refresh Token 7 天）
- RBAC：7 个角色 × 15 个权限码
- 登录安全：5 次失败锁定 15 分钟
- 密码最低 8 位
- 支持 MFA（TOTP）、SSO（SAML 2.0）、LDAP/AD

### 17.2 数据安全

- 字段级加密：AES-256-GCM
- 4 级密级：public / internal / confidential / secret
- 租户级数据隔离

### 17.3 网络安全

- 仅 nginx 暴露 80 端口（S-7）
- 安全响应头（S-12）：X-Content-Type-Options, X-Frame-Options, CSP, etc.
- 速率限制：全局 100/min，登录 10/min

---

## 十八、CI/CD 流水线

### 18.1 CI 流程（.github/workflows/ci.yml）

| 步骤 | 说明 |
|------|------|
| 前端测试 | Node 20 + npm ci + vitest |
| 后端测试 | Python 3.11 + ruff lint + mypy + pytest + benchmark |
| 镜像构建 | `docker compose build` |
| 代码覆盖率 | PR 评论（绿色 >= 70%，橙色 >= 50%） |

### 18.2 CD 流程

- 仅 `main` 分支 push 触发自动部署
- 通过 SSH 部署到生产服务器
- 部署步骤：git pull → docker compose pull → up -d → health check

---

## 十九、常见问题排查

### 19.1 启动失败

**Q: 容器启动后立即退出？**

检查日志：
```bash
docker compose logs backend
```

常见原因：
- `.env` 中密钥未替换，`secrets_check.py` 拒绝启动
- PostgreSQL 连接失败（检查密码是否一致）
- 端口冲突（确保 80 端口未被占用）

**Q: Ollama 模型拉取失败？**

国内网络环境，检查 `.env` 中 `HF_ENDPOINT=hf-mirror.com` 是否生效。Ollama 模型拉取可能需要代理。

**Q: 内存不足？**

最小值 12GB，推荐 24GB。可以临时减少不必要的服务：
```bash
# 注释掉监控相关服务
# prometheus, grafana, alertmanager, node-exporter, postgres-exporter, redis-exporter
```

### 19.2 运行时问题

**Q: 对话返回空或无响应？**

检查 Ollama 服务状态：
```bash
docker compose logs ollama
curl http://localhost:11434/api/tags
```

**Q: 文档上传后无法搜索？**

检查 Celery Worker 日志：
```bash
docker compose logs celery-worker-document
docker compose logs celery-worker-embedding
```

**Q: ES 搜索无结果？**

检查 ES 索引状态：
```bash
curl -u elastic:${ELASTIC_PASSWORD} http://localhost:9200/_cat/indices
```

**Q: 前端页面白屏或 API 报错？**

检查 nginx 配置和浏览器 Console。确保 `NEXT_PUBLIC_API_URL` 为空字符串（通过 nginx 反代）。

---

## 二十、备份与恢复

### 20.1 手动备份

```bash
# 通过 API 触发备份
curl -X POST http://localhost/api/v1/ops/backup
```

### 20.2 一键恢复

```bash
# 通过 API 恢复
curl -X POST http://localhost/api/v1/ops/backup/{backup_id}/restore
```

### 20.3 手动备份数据卷

```bash
# 备份 PostgreSQL
docker compose exec postgres pg_dump -U rag_user rag_knowlg > backup.sql

# 恢复 PostgreSQL
docker compose exec -T postgres psql -U rag_user rag_knowlg < backup.sql
```

---

## 二十一、项目目录结构

```
rag-knowlg/
├── .github/workflows/ci.yml          # CI/CD 流水线
├── backend/                           # 后端服务（Python FastAPI）
│   ├── app/
│   │   ├── main.py                    # FastAPI 应用入口
│   │   ├── metrics.py                 # Prometheus 自定义指标
│   │   ├── api/v1/                    # 11 个 API 路由模块
│   │   │   ├── auth.py                # 认证接口
│   │   │   ├── chat.py                # 对话接口（SSE 流式）
│   │   │   ├── knowledge.py           # 知识库接口
│   │   │   ├── approval.py            # 审批接口
│   │   │   ├── skill.py               # 技能市场接口
│   │   │   ├── agent.py               # Agent 接口
│   │   │   ├── analytics.py           # 数据看板接口
│   │   │   ├── admin.py               # 系统管理接口
│   │   │   ├── ops.py                 # 运维管控接口
│   │   │   ├── search.py              # 全局搜索接口
│   │   │   └── notification.py        # 通知中心接口
│   │   ├── core/                      # 核心基础设施层
│   │   │   ├── config.py              # Pydantic Settings 配置管理
│   │   │   ├── database.py            # SQLAlchemy async 引擎
│   │   │   ├── security.py            # JWT/RBAC/MFA/SSO/LDAP
│   │   │   ├── data_security.py       # AES-256-GCM 加密
│   │   │   ├── logging.py             # Loguru 日志配置
│   │   │   ├── prompt_manager.py      # Prompt 管理
│   │   │   ├── notify.py              # 通知服务
│   │   │   ├── docker_client.py       # Docker 客户端
│   │   │   ├── secrets_check.py       # 启动密钥校验
│   │   │   └── item_status_machine.py # 状态机
│   │   ├── middleware/                # 中间件层
│   │   │   ├── auth_middleware.py      # 认证中间件
│   │   │   ├── audit_middleware.py     # 审计中间件
│   │   │   └── rate_limit.py          # 滑动窗口限流
│   │   ├── models/                    # 9 个数据模型模块
│   │   │   ├── user.py, knowledge.py, chat.py, approval.py
│   │   │   ├── agent.py, skill.py, analytics.py, audit.py, ops.py
│   │   ├── rag/                       # RAG 引擎（12 个模块）
│   │   │   ├── retriever.py           # HybridRetriever 三路混合检索
│   │   │   ├── generator.py           # ResponseGenerator 流式生成
│   │   │   ├── embedding.py           # EmbeddingManager
│   │   │   ├── reranker.py            # Reranker 重排
│   │   │   ├── intent.py              # IntentClassifier 意图识别
│   │   │   ├── query_rewrite.py       # QueryRewriter 查询改写
│   │   │   ├── qa_generator.py        # QAGenerator QA 对生成
│   │   │   ├── skill_engine.py        # SkillEngine 技能执行
│   │   │   ├── agent_engine.py        # AgentOrchestrator Agent 执行
│   │   │   ├── llm_router.py          # LLM 任务路由
│   │   │   ├── milvus_client.py, es_client.py, graph_client.py
│   │   │   ├── graph_init.py, entity_extractor.py
│   │   │   ├── evaluation.py, init_indexes.py
│   │   ├── schemas/                   # Pydantic Schema
│   │   ├── services/hot_questions.py  # 热门问题服务
│   │   └── workers/                   # 12 个 Celery 任务模块
│   │       ├── celery_app.py           # Celery 配置 + 定时任务
│   │       ├── document_parser.py, embedding_task.py
│   │       ├── graph_builder.py, qa_generator.py
│   │       ├── analytics_task.py, hot_questions_task.py
│   │       ├── approval_timeout.py, agent_scheduler.py
│   │       ├── audit_task.py, ops_task.py
│   │       ├── backup_task.py, business_metrics_collector.py
│   ├── migrations/                    # 35 个 Alembic 迁移版本
│   ├── scripts/                       # 运维脚本
│   ├── tests/                         # 测试（unit/integration/benchmark/api）
│   ├── Dockerfile, entrypoint.sh
│   ├── requirements.txt, requirements-dev.txt
│   ├── alembic.ini, pytest.ini, mypy.ini, ruff.toml
├── frontend/                          # 前端服务（Next.js 14 + Ant Design 5）
│   ├── src/
│   │   ├── app/                       # 13 个页面路由
│   │   ├── components/                # 7 个组件目录（32+ 组件）
│   │   ├── services/api.ts, sse.ts    # API 服务层
│   │   ├── stores/index.ts            # Zustand 状态管理
│   │   └── types/index.ts             # TypeScript 类型定义
│   ├── Dockerfile, next.config.js, tsconfig.json
│   ├── package.json, vitest.config.ts
├── nginx/                             # Nginx 反向代理配置
│   ├── Dockerfile, nginx.conf
├── elasticsearch/                     # ES 自构建镜像（+ik 中文分词）
│   └── Dockerfile
├── monitoring/                        # 监控栈
│   ├── prometheus.yml, alert_rules.yml, alertmanager.yml
│   └── grafana/dashboards/            # 6 个预置看板
├── scripts/                           # 初始化脚本
│   ├── seed_data.py                    # 种子数据
│   └── generate_secrets.sh            # 密钥生成
├── .env.example                       # 环境变量模板
├── docker-compose.yml                 # 20+ 服务编排
└── docs/                              # 设计文档
```

---

## 附录：快速启动命令速查

```bash
# 1. 克隆
git clone https://github.com/superd-yx/rag-knowlg.git
cd rag-knowlg

# 2. 配置环境变量
cp .env.example .env
# 编辑 .env，替换所有 [必填] 密钥

# 3. 启动全部服务
docker compose up -d

# 4. 查看启动日志
docker compose logs -f

# 5. 初始化种子数据
docker compose exec backend python /app/scripts/seed_data.py

# 6. 访问 http://localhost
# 默认账号: admin / admin123

# 重启单个服务
docker compose restart backend

# 查看服务状态
docker compose ps

# 停止所有服务
docker compose down

# 停止并删除数据卷（谨慎！）
docker compose down -v
```