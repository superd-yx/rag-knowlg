# 制造业知识库 Agent 系统

面向企业的知识库 Agent 系统，支持文档解析、智能对话、内容审批、数据看板等功能，可对接制造业内部系统。

## 技术栈

| 层级 | 技术 |
|------|------|
| 后端框架 | Python FastAPI + SQLAlchemy 2.0 (async) |
| 前端框架 | Next.js 14 + React 18 + Ant Design 5 + Zustand |
| 数据库 | PostgreSQL + pgvector |
| 向量数据库 | Milvus |
| 缓存 | Redis |
| 搜索引擎 | Elasticsearch |
| 对象存储 | MinIO |
| RAG 引擎 | LangChain + Sentence-Transformers + BGE-M3 |
| 认证 | JWT + RBAC 权限模型 |

## 快速开始

### 环境要求

- Python 3.11+
- Node.js 18+
- Docker & Docker Compose（完整部署模式）

### 方式一：Docker 完整部署（推荐）

```bash
# 1. 克隆仓库
git clone https://github.com/superd-yx/rag-knowlg.git
cd rag-knowlg

# 2. 配置环境变量
cp .env.example .env
# 编辑 .env，填入 LLM_API_KEY 等必要配置

# 3. 启动全部服务
docker-compose up -d

# 4. 等待服务就绪后，初始化种子数据
docker-compose exec backend python scripts/seed_data.py

# 5. 访问
# 前端: http://localhost:3000
# 后端 API: http://localhost:8000/docs
```

### 方式二：本地开发模式（无 Docker）

适用于本地快速调试，使用 SQLite 替代 PostgreSQL。

```bash
# 1. 克隆仓库
git clone https://github.com/superd-yx/rag-knowlg.git
cd rag-knowlg

# 2. 配置环境变量
cp .env.example .env
# 修改 .env 中 DATABASE_URL 为 SQLite:
# DATABASE_URL=sqlite+aiosqlite:///./data/rag_knowlg.db

# 3. 安装后端依赖
cd backend
pip install -r requirements.txt
pip install bcrypt==4.2.1

# 4. 初始化种子数据
cd ..
python scripts/seed_data.py

# 5. 启动后端服务
cd backend
uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

# 6. 启动前端服务（新终端）
cd frontend
npm install
npm run dev

# 7. 访问
# 前端: http://localhost:3000
# 后端 API: http://localhost:8000/docs
```

## 默认账号

| 角色 | 用户名 | 密码 |
|------|--------|------|
| 超级管理员 | admin | admin123 |

## 项目结构

```
rag-knowlg/
├── backend/                    # 后端服务
│   ├── app/
│   │   ├── api/v1/             # API 路由
│   │   │   ├── auth.py         # 认证接口
│   │   │   ├── knowledge.py    # 知识库接口
│   │   │   ├── chat.py         # 对话接口 (SSE)
│   │   │   ├── approval.py     # 审批接口
│   │   │   ├── analytics.py    # 数据看板接口
│   │   │   └── admin.py        # 管理接口
│   │   ├── core/               # 核心模块
│   │   │   ├── config.py       # 配置管理
│   │   │   ├── database.py     # 数据库连接
│   │   │   └── security.py     # 安全认证 (JWT/RBAC)
│   │   ├── models/             # 数据模型
│   │   ├── schemas/            # Pydantic 校验
│   │   ├── middleware/         # 中间件
│   │   ├── rag/                # RAG 引擎
│   │   └── workers/            # 异步任务
│   ├── requirements.txt
│   └── Dockerfile
├── frontend/                   # 前端服务
│   └── src/
│       ├── app/                # 页面
│       │   ├── login/          # 登录页
│       │   ├── chat/           # 智能对话
│       │   ├── knowledge/      # 知识管理
│       │   ├── approval/       # 审批工作台
│       │   ├── analytics/      # 数据看板
│       │   └── admin/          # 系统管理
│       ├── services/api.ts     # API 服务层
│       └── stores/index.ts     # Zustand 状态管理
├── scripts/seed_data.py        # 种子数据脚本
├── docker-compose.yml          # Docker 编排
└── .env.example                # 环境变量模板
```

## 种子数据

预设 5 条制造业知识：

1. CNC 数控机床日常维护规程
2. SMT 贴片机操作规范
3. 注塑成型工艺参数标准
4. 设备故障诊断与维修流程
5. 制造业安全生产规范

## 功能模块

- **智能对话**：基于 RAG 的知识问答，SSE 流式回复，多轮对话
- **知识管理**：文档上传、解析、切片、问答对生成
- **审批工作台**：内容审批流程，支持自动审核 + 人工审核
- **数据看板**：知识库统计、对话分析、埋点追踪
- **系统管理**：用户管理、角色权限 (RBAC)
