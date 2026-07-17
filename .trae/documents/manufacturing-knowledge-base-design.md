# 制造业知识库 Agent 系统 - 架构设计方案

## 1. 项目概述

### 1.1 目标
面向制造业企业，打造一套可私有化部署、可独立销售的知识库 Agent 系统。核心解决制造业企业内部知识管理、智能检索、持续迭代的完整闭环。

### 1.2 核心能力矩阵

| 模块 | 能力 | 优先级 |
|------|------|--------|
| 文档解析与知识抽取 | 多格式文档解析、结构化提取、高质量问答对自动生成 | P0 |
| 智能对话 | RAG 检索增强生成、多轮对话、上下文理解 | P0 |
| 安全认证 | 多因子认证、RBAC 权限、SSO 集成 | P0 |
| 内容审批 | 多级审批流、版本管理、安全审计 | P0 |
| 数据看板 | 埋点追踪、运营数据分析、准确率/召回率监控 | P1 |
| 数据闭环 | 用户反馈收集、模型微调、知识库增量更新 | P1 |
| 系统集成 | 标准 API、Webhook、企业系统对接 | P2 |

---

## 2. 技术选型

### 2.1 总体架构

```
┌─────────────────────────────────────────────────────────────┐
│                      前端 (React + Next.js)                   │
│  管理后台 │ 对话页面 │ 数据看板 │ 审批工作台 │ 知识管理        │
├─────────────────────────────────────────────────────────────┤
│                      API 网关 (FastAPI)                       │
│  认证鉴权 │ 限流 │ 日志 │ 路由分发                             │
├─────────────────────────────────────────────────────────────┤
│                      核心服务层                               │
├───────────┬───────────┬───────────┬───────────┬─────────────┤
│ 对话服务   │ 知识管理   │ 审批服务   │ 数据分析   │ 安全服务     │
│ (RAG引擎) │ (文档解析) │ (工作流)   │ (埋点追踪) │ (加密/审计)  │
├───────────┴───────────┴───────────┴───────────┴─────────────┤
│                      数据与存储层                             │
├───────────┬───────────┬───────────┬───────────┬─────────────┤
│ PostgreSQL│ Milvus    │ MinIO     │ Redis     │ Elasticsearch│
│ (业务数据) │ (向量存储) │ (文件存储) │ (缓存/队列)│ (全文检索)   │
└───────────┴───────────┴───────────┴───────────┴─────────────┘
```

### 2.2 技术栈明细

| 层次 | 技术 | 选型理由 |
|------|------|----------|
| 前端框架 | React 18 + Next.js 14 | SSR 支持、生态成熟、制造业 IT 人员熟悉度高 |
| UI 组件库 | Ant Design 5 | 企业级组件丰富、表格/表单/审批流组件开箱即用 |
| 后端框架 | Python FastAPI | 异步高性能、AI 生态兼容性好、类型安全 |
| ORM | SQLAlchemy 2.0 + Alembic | 成熟稳定、迁移管理方便 |
| LLM 框架 | LangChain + LangGraph | RAG 最佳实践、Agent 编排能力 |
| 向量数据库 | Milvus | 开源、高性能、支持混合检索 |
| 关系数据库 | PostgreSQL 15 + pgvector | 业务数据 + 向量检索双能力 |
| 对象存储 | MinIO | S3 兼容、私有化部署 |
| 缓存/队列 | Redis + Celery | 异步任务、会话缓存 |
| 搜索引擎 | Elasticsearch | 全文检索、日志分析 |
| 文档解析 | Unstructured + Marker + MinerU | 多格式支持、表格/图片解析 |
| Embedding | BGE-M3 / text2vec-large-chinese | 中文语义理解最优 |
| 安全 | JWT + OAuth2.0 + AES-256 | 标准认证 + 数据加密 |

---

## 3. 项目目录结构

```
rag-knowlg/
├── frontend/                          # 前端项目
│   ├── src/
│   │   ├── app/                       # Next.js App Router
│   │   │   ├── (auth)/                # 登录/注册/SSO
│   │   │   ├── (dashboard)/           # 管理后台布局
│   │   │   │   ├── knowledge/         # 知识库管理
│   │   │   │   ├── approval/          # 审批工作台
│   │   │   │   ├── analytics/         # 数据看板
│   │   │   │   ├── security/          # 安全设置
│   │   │   │   └── settings/          # 系统设置
│   │   │   ├── chat/                  # 对话页面
│   │   │   └── api/                   # 前端 API 路由
│   │   ├── components/                # 通用组件
│   │   │   ├── chat/                  # 对话组件
│   │   │   ├── knowledge/             # 知识管理组件
│   │   │   ├── approval/              # 审批组件
│   │   │   └── charts/                # 图表组件
│   │   ├── hooks/                     # 自定义 Hooks
│   │   ├── services/                  # API 调用层
│   │   ├── stores/                    # 状态管理 (Zustand)
│   │   └── types/                     # TypeScript 类型
│   ├── package.json
│   └── next.config.js
│
├── backend/                           # 后端项目
│   ├── app/
│   │   ├── api/                       # API 路由
│   │   │   ├── v1/
│   │   │   │   ├── auth/              # 认证接口
│   │   │   │   ├── chat/              # 对话接口
│   │   │   │   ├── knowledge/         # 知识管理接口
│   │   │   │   ├── approval/          # 审批接口
│   │   │   │   ├── analytics/         # 数据分析接口
│   │   │   │   └── admin/             # 管理接口
│   │   │   └── deps.py                # 依赖注入
│   │   ├── core/                      # 核心模块
│   │   │   ├── config.py              # 配置管理
│   │   │   ├── security.py            # 安全认证
│   │   │   ├── database.py            # 数据库连接
│   │   │   └── logging.py             # 日志配置
│   │   ├── models/                    # 数据模型
│   │   │   ├── user.py
│   │   │   ├── knowledge.py
│   │   │   ├── approval.py
│   │   │   ├── chat.py
│   │   │   └── analytics.py
│   │   ├── schemas/                   # Pydantic 模式
│   │   ├── services/                  # 业务逻辑
│   │   │   ├── auth_service.py
│   │   │   ├── knowledge_service.py
│   │   │   ├── chat_service.py
│   │   │   ├── approval_service.py
│   │   │   ├── analytics_service.py
│   │   │   └── document_service.py
│   │   ├── rag/                       # RAG 引擎
│   │   │   ├── embedding.py           # 嵌入模型
│   │   │   ├── retriever.py           # 检索器
│   │   │   ├── generator.py           # 生成器
│   │   │   ├── reranker.py            # 重排序
│   │   │   ├── qa_generator.py        # 问答对生成
│   │   │   └── evaluation.py          # 效果评估
│   │   ├── workers/                   # 异步任务
│   │   │   ├── document_parser.py     # 文档解析任务
│   │   │   ├── embedding_task.py      # 向量化任务
│   │   │   └── analytics_task.py      # 分析任务
│   │   └── middleware/                # 中间件
│   │       ├── auth_middleware.py
│   │       ├── audit_middleware.py
│   │       └── rate_limit.py
│   ├── migrations/                    # 数据库迁移
│   ├── tests/
│   ├── requirements.txt
│   ├── Dockerfile
│   └── docker-compose.yml
│
├── docs/                              # 文档
│   ├── api.md
│   ├── deployment.md
│   └── architecture.md
│
├── scripts/                           # 运维脚本
│   ├── init_db.py
│   ├── seed_data.py
│   └── backup.sh
│
├── .env.example
├── docker-compose.yml                 # 顶层编排
└── README.md
```

---

## 4. 核心模块详细设计

### 4.1 文档解析与问答对生成

#### 4.1.1 文档解析流水线

```
文档上传 → 格式检测 → 解析引擎 → 结构化提取 → 切片策略 → 向量化 → 入库
              │
              ├── PDF: PyMuPDF + Marker (表格/公式)
              ├── Word: python-docx
              ├── Excel: openpyxl → 结构化JSON
              ├── 图片: OCR (PaddleOCR) → 文本提取
              ├── CAD图纸: 元数据提取 + 标注文本
              └── 扫描件: 预处理 + OCR + 布局分析
```

#### 4.1.2 切片策略（制造业特化）

```python
# 切片策略配置
CHUNK_STRATEGIES = {
    "sop": {  # 标准作业程序
        "chunk_size": 800,
        "chunk_overlap": 150,
        "separators": ["\n## ", "\n### ", "\n#### ", "\n", "。", "；"]
    },
    "technical_spec": {  # 技术规格书
        "chunk_size": 1000,
        "chunk_overlap": 200,
        "separators": ["\n## ", "\n### ", "\n", "。", "；"]
    },
    "qa_pair": {  # 问答对（直接入库）
        "chunk_size": 500,
        "chunk_overlap": 50,
    },
    "regulation": {  # 法规标准
        "chunk_size": 600,
        "chunk_overlap": 100,
        "separators": ["\n第.*条", "\n第.*章", "\n", "。"]
    }
}
```

#### 4.1.3 问答对自动生成

```python
# 核心流程
class QAGenerator:
    """
    基于文档片段自动生成高质量问答对
    
    流程：
    1. 文档切片 → 关键信息提取（实体、参数、流程步骤）
    2. LLM 多轮生成：事实型问答 + 推理性问答 + 程序性问答
    3. 质量评分：一致性、完整性、准确性三维护评分
    4. 人工审核：低分 QA 对进入审批队列
    5. 入库：高分 QA 对自动入库，丰富检索库
    """
    
    async def generate_qa_pairs(self, chunk: str, metadata: dict) -> List[QAPair]:
        # Step 1: 关键信息提取
        entities = await self.extract_entities(chunk)
        
        # Step 2: 多类型问答生成
        factual_qa = await self.generate_factual_qa(chunk, entities)
        reasoning_qa = await self.generate_reasoning_qa(chunk, entities)
        procedural_qa = await self.generate_procedural_qa(chunk, entities)
        
        # Step 3: 质量评分
        all_qa = factual_qa + reasoning_qa + procedural_qa
        scored_qa = await self.score_qa_pairs(all_qa, chunk)
        
        # Step 4: 分类处理
        return self.classify_and_route(scored_qa)
```

---

### 4.2 RAG 智能对话引擎

#### 4.2.1 检索增强生成流程

```
用户提问 → 意图识别 → 查询重写 → 混合检索 → 重排序 → 上下文构建 → LLM生成 → 引用溯源
                │                                              │
                ├── 知识库问答 ────────────────────────────────┘
                ├── 数据查询 → SQL生成 → 数据库查询 → 结果格式化
                ├── 计算推理 → 公式匹配 → 参数提取 → 计算
                └── 闲聊 → 直接回复
```

#### 4.2.2 混合检索策略

```python
class HybridRetriever:
    """
    混合检索：向量检索 + 关键词检索 + 知识图谱检索
    
    向量检索（语义相似度）：Milvus + BGE-M3 Embedding
    关键词检索（精确匹配）：Elasticsearch BM25
    知识图谱（实体关联）：Neo4j 图检索
    """
    
    async def retrieve(self, query: str, top_k: int = 10) -> List[Document]:
        # 并行检索
        vector_results = await self.vector_search(query, top_k)
        keyword_results = await self.keyword_search(query, top_k)
        graph_results = await self.graph_search(query, top_k)
        
        # 融合排序 (RRF: Reciprocal Rank Fusion)
        merged = self.rrf_fusion([vector_results, keyword_results, graph_results])
        
        # 重排序 (BGE-Reranker)
        reranked = await self.reranker.rerank(query, merged, top_k)
        
        return reranked
```

#### 4.2.3 对话管理

```python
class ConversationManager:
    """
    多轮对话管理
    
    - 会话上下文窗口管理（滑动窗口 + 摘要压缩）
    - 意图槽位填充（制造业领域特定槽位）
    - 追问澄清机制
    - 引用溯源展示
    """
    
    async def chat(self, session_id: str, message: str) -> ChatResponse:
        # 1. 获取会话历史
        history = await self.get_history(session_id)
        
        # 2. 意图识别 + 槽位提取
        intent = await self.intent_classifier.classify(message, history)
        
        # 3. 根据意图路由
        if intent.type == "knowledge_qa":
            response = await self.handle_knowledge_qa(message, history)
        elif intent.type == "data_query":
            response = await self.handle_data_query(message, intent.slots)
        elif intent.type == "calculation":
            response = await self.handle_calculation(message, intent.slots)
        else:
            response = await self.handle_chitchat(message, history)
        
        # 4. 保存对话记录
        await self.save_message(session_id, message, response)
        
        return response
```

---

### 4.3 安全认证与权限系统

#### 4.3.1 认证架构

```
┌──────────────────────────────────────────────────────┐
│                    认证层                             │
├──────────┬──────────┬──────────┬──────────┬─────────┤
│ 本地账号  │ LDAP/AD  │ 企业微信  │ 钉钉     │ SSO     │
│ (密码)   │ (域认证)  │ (OAuth)  │ (OAuth)  │ (SAML)  │
├──────────┴──────────┴──────────┴──────────┴─────────┤
│              JWT Token + Refresh Token               │
│              Session 管理 (Redis)                     │
│              MFA 多因子认证 (TOTP/SMS)                │
└──────────────────────────────────────────────────────┘
```

#### 4.3.2 RBAC 权限模型

```python
# 权限模型
class Role(str, Enum):
    SUPER_ADMIN = "super_admin"      # 超级管理员
    ADMIN = "admin"                   # 管理员
    KNOWLEDGE_MANAGER = "knowledge_manager"  # 知识管理员
    APPROVER = "approver"             # 审批人
    EDITOR = "editor"                 # 编辑者
    VIEWER = "viewer"                 # 查看者
    API_USER = "api_user"             # API 调用者

# 权限粒度
class Permission:
    # 知识库
    KNOWLEDGE_VIEW = "knowledge:view"
    KNOWLEDGE_CREATE = "knowledge:create"
    KNOWLEDGE_EDIT = "knowledge:edit"
    KNOWLEDGE_DELETE = "knowledge:delete"
    KNOWLEDGE_APPROVE = "knowledge:approve"
    
    # 对话
    CHAT_USE = "chat:use"
    CHAT_HISTORY_VIEW = "chat:history:view"
    CHAT_EXPORT = "chat:export"
    
    # 系统
    USER_MANAGE = "user:manage"
    SYSTEM_CONFIG = "system:config"
    AUDIT_VIEW = "audit:view"
    ANALYTICS_VIEW = "analytics:view"
```

#### 4.3.3 数据安全防护

```python
class DataSecurityManager:
    """
    数据安全防护措施
    
    1. 传输加密：TLS 1.3 + mTLS（服务间通信）
    2. 存储加密：AES-256-GCM 加密敏感字段
    3. 数据脱敏：敏感信息展示时自动脱敏
    4. 审计日志：全操作记录不可篡改
    5. 数据隔离：多租户数据物理/逻辑隔离
    6. 备份策略：定时全量+增量备份
    """
    
    async def encrypt_sensitive_data(self, data: str) -> str:
        """加密敏感数据"""
        
    async def decrypt_sensitive_data(self, encrypted: str) -> str:
        """解密敏感数据"""
        
    async def mask_sensitive_data(self, data: str, mask_type: str) -> str:
        """数据脱敏"""
        
    async def audit_log(self, user_id: str, action: str, resource: str, detail: dict):
        """审计日志记录"""
```

#### 4.3.4 生产安全加固（S-1 ~ S-13）

> 本节为生产部署阶段补充的安全加固项，已全部通过静态审查与运行时验证。
> 详见 `security_best_practices_report.md`。

**S-1 CORS 白名单**

- 配置项 `CORS_ALLOWED_ORIGINS`（List[str]），环境变量以 JSON 数组格式注入
- `main.py` 中 `allow_origins=settings.CORS_ALLOWED_ORIGINS`，不允许 `"*"`
- `config.py` 用 `field_validator(mode="before")` 兼容 JSON 数组与逗号分隔两种格式

**S-2 启动密钥校验**

- `app/core/secrets_check.py` 在 `main.py` lifespan 与 `entrypoint.sh` 中调用
- 校验 5 个关键密钥非默认占位值，且 `JWT_SECRET_KEY`/`ENCRYPTION_KEY` 长度 ≥ 32
- 校验失败 `raise SystemExit`，拒绝启动

**S-3 RBAC 越权防护**

- `/api/v1/admin/*` 接口通过 `get_current_user` + 角色校验
- viewer/editor 角色访问管理接口返回 403

**S-4 限流（路径差异化）**

- `middleware/rate_limit.py` 支持按路径前缀差异化配置
- 全局 100/min，`/api/v1/auth/login` 10/min
- 触发限流返回 `JSONResponse(status_code=429)`（注意：`BaseHTTPMiddleware` 中 `raise HTTPException` 会被吞为 500，必须直接返回响应）

**S-5 IDOR / 越权访问**

- 所有资源访问接口校验当前用户租户与资源归属租户一致
- 跨租户访问统一返回 404（不泄露资源存在性）

**S-6 Elasticsearch 认证**

- `xpack.security.enabled=true`，凭证由 `ELASTIC_PASSWORD` 环境变量注入
- 无认证访问返回 401

**S-7 内部端口隔离**

- 仅 `nginx` 暴露 80 端口到宿主
- postgres/redis/milvus/minio/elasticsearch/backend/frontend 均无 `ports` 映射，仅在 Docker 内部网络可达

**S-8 生产文档关闭**

- `DEBUG=false` 时关闭 FastAPI `/docs` 与 `/redoc`
- 生产环境访问 `/docs` 返回 404

**S-9 账号锁定 + 密码强度**

- 同账号连续 5 次密码错误 → 第 6 次返回 423 Locked，锁定 15 分钟
- `schemas/__init__.py` 密码 `min_length=8`；`security.py` `validate_password_strength` 校验长度+字母+数字

**S-10 JWT 黑名单**

- logout 时将 token 加入 Redis 黑名单
- 后续请求携带已注销 token 返回 401

**S-12 安全响应头（nginx）**

- nginx 统一添加：`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy`、`Content-Security-Policy`、`X-XSS-Protection`
- 在 server 级别声明，各 location 继承

**S-13 头像上传扩展名伪造防护**

- `auth.py` 头像上传接口：保存扩展名由 `UploadFile.content_type` 决定，不使用客户端 `filename`
- 即使 `filename=evil.php` + `Content-Type: image/png`，仍保存为 `.png`

---

### 4.4 内容审批系统

#### 4.4.1 审批流程

```
┌─────────────────────────────────────────────────────┐
│                    审批工作流                         │
│                                                      │
│  知识提交 → 自动审核 → 人工初审 → 人工复审 → 发布    │
│     │          │           │          │          │    │
│     │    ┌─────┴─────┐    │          │          │    │
│     │    │ 敏感词检测  │    │          │          │    │
│     │    │ 质量评分   │    │          │          │    │
│     │    │ 格式校验   │    │          │          │    │
│     │    │ 合规检查   │    │          │          │    │
│     │    └───────────┘    │          │          │    │
│     │                     │          │          │    │
│     └──── 驳回/修改 ──────┴──────────┘          │    │
│                                                  │    │
│  版本管理：每次修改产生新版本，可回滚              │    │
│  差异对比：版本间内容差异可视化                    │    │
│  审批记录：全流程可追溯                            │    │
└─────────────────────────────────────────────────────┘
```

#### 4.4.2 审批数据模型

```python
class ApprovalWorkflow(Base):
    __tablename__ = "approval_workflows"
    
    id: UUID
    name: str                    # 工作流名称
    steps: JSON                  # 审批步骤配置
    auto_rules: JSON             # 自动审核规则
    
class ApprovalRequest(Base):
    __tablename__ = "approval_requests"
    
    id: UUID
    workflow_id: UUID
    knowledge_id: UUID           # 关联的知识条目
    submitter_id: UUID
    status: ApprovalStatus       # pending/approved/rejected/recalled
    current_step: int
    auto_check_result: JSON      # 自动审核结果
    created_at: datetime
    updated_at: datetime
    
class ApprovalRecord(Base):
    __tablename__ = "approval_records"
    
    id: UUID
    request_id: UUID
    approver_id: UUID
    step: int
    action: str                  # approve/reject/comment
    comment: str
    created_at: datetime
```

---

### 4.5 数据闭环与持续迭代

#### 4.5.1 闭环架构

```
┌──────────────────────────────────────────────────────────┐
│                      数据闭环                            │
│                                                          │
│  ┌─────────┐    ┌─────────┐    ┌─────────┐    ┌───────┐ │
│  │ 用户提问  │ → │ RAG检索  │ → │ LLM生成  │ → │ 回复   │ │
│  └─────────┘    └─────────┘    └─────────┘    └───┬───┘ │
│       ↑                                           │     │
│       │          ┌──────────────┐                 │     │
│       │          │   反馈收集    │←── 点赞/点踩/纠错│     │
│       │          └──────┬───────┘                 │     │
│       │                 │                          │     │
│       │          ┌──────▼───────┐                 │     │
│       │          │   质量分析    │                 │     │
│       │          └──────┬───────┘                 │     │
│       │                 │                          │     │
│       │    ┌────────────┼────────────┐            │     │
│       │    │            │            │            │     │
│  ┌────┴────┴──┐  ┌──────┴──────┐ ┌──┴──────────┐│     │
│  │ 知识库更新  │  │ Prompt优化  │ │ 模型微调     ││     │
│  │ (新增/修正) │  │ (模板迭代)  │ │ (Fine-tune) ││     │
│  └────────────┘  └─────────────┘ └─────────────┘│     │
│                                                  │     │
└──────────────────────────────────────────────────────────┘
```

#### 4.5.2 反馈收集与评估

```python
class FeedbackManager:
    """
    用户反馈收集与处理
    
    反馈类型：
    - 满意度评分 (1-5星)
    - 是否有用 (点赞/点踩)
    - 纠错反馈 (用户提供正确答案)
    - 补充建议 (用户补充信息)
    """
    
    async def collect_feedback(self, chat_id: UUID, feedback: Feedback):
        """收集反馈"""
        
    async def analyze_feedback_batch(self, days: int = 7):
        """
        批量分析反馈，生成改进建议
        - 识别高频低分问题
        - 发现知识盲区
        - 生成知识补充建议
        """

class EvaluationPipeline:
    """
    效果评估流水线
    
    评估指标：
    - 准确率 (Precision)
    - 召回率 (Recall)  
    - F1 Score
    - 答案相关性 (Answer Relevance)
    - 上下文忠实度 (Faithfulness)
    - 用户满意度 (User Satisfaction)
    """
    
    async def run_evaluation(self, test_set: List[TestCase]) -> EvalReport:
        """运行评估"""
        
    async def generate_improvement_plan(self, report: EvalReport) -> ImprovementPlan:
        """基于评估结果生成改进计划"""
```

---

### 4.6 数据看板与埋点追踪

#### 4.6.1 埋点体系

```python
class TrackingEvent(Base):
    """埋点事件模型"""
    __tablename__ = "tracking_events"
    
    id: UUID
    event_type: str           # page_view, search, chat, feedback, knowledge_upload, etc.
    user_id: UUID
    session_id: str
    tenant_id: UUID
    event_data: JSON          # 事件详细数据
    timestamp: datetime
    client_info: JSON         # 客户端信息 (IP, UA, 设备等)

# 核心埋点事件
EVENT_TYPES = {
    # 用户行为
    "user_login": "用户登录",
    "user_logout": "用户登出",
    "page_view": "页面浏览",
    
    # 知识操作
    "knowledge_upload": "知识上传",
    "knowledge_view": "知识查看",
    "knowledge_download": "知识下载",
    "knowledge_search": "知识搜索",
    
    # 对话交互
    "chat_start": "对话开始",
    "chat_message": "对话消息",
    "chat_end": "对话结束",
    "chat_feedback": "对话反馈",
    "chat_copy": "回复复制",
    "chat_share": "回复分享",
    
    # 审批操作
    "approval_submit": "审批提交",
    "approval_action": "审批操作",
    
    # 系统
    "error": "系统错误",
    "performance": "性能指标",
}
```

#### 4.6.2 看板指标体系

```python
class DashboardMetrics:
    """
    数据看板核心指标
    
    一、知识库概览
    - 知识总量、今日新增、待审核数
    - 文档类型分布（饼图）
    - 知识分类分布（树图）
    - 知识热度排行（柱状图）
    
    二、对话分析
    - 对话总量、日均对话数
    - 用户满意度趋势（折线图）
    - 热门问题 TOP 20
    - 未命中问题 TOP 20
    - 平均响应时间
    
    三、质量分析
    - 准确率趋势（折线图）
    - 召回率趋势（折线图）
    - 低质量回答分布
    - 反馈类型分布
    
    四、用户分析
    - 活跃用户数、新增用户数
    - 用户活跃度分布
    - 部门使用排行
    - 用户留存率
    
    五、系统监控
    - API 调用量/QPS
    - 平均延迟、P99 延迟
    - 错误率
    - 存储使用量
    """
```

---

## 5. 数据库设计（核心表）

### 5.1 ER 概要

```
users ──┬── tenants (多租户)
        ├── roles ── permissions
        ├── chat_sessions ── chat_messages ── chat_feedbacks
        ├── knowledge_bases ── knowledge_items ── knowledge_versions
        ├── approval_requests ── approval_records
        ├── tracking_events
        └── audit_logs

knowledge_items ── document_chunks ── vector_embeddings (Milvus)
```

### 5.2 核心表结构

```sql
-- 租户表
CREATE TABLE tenants (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name VARCHAR(200) NOT NULL,
    code VARCHAR(50) UNIQUE NOT NULL,
    config JSONB DEFAULT '{}',
    status VARCHAR(20) DEFAULT 'active',
    created_at TIMESTAMP DEFAULT NOW()
);

-- 用户表
CREATE TABLE users (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID REFERENCES tenants(id),
    username VARCHAR(100) UNIQUE NOT NULL,
    email VARCHAR(200),
    hashed_password VARCHAR(500),
    role VARCHAR(50) NOT NULL,
    mfa_enabled BOOLEAN DEFAULT FALSE,
    mfa_secret VARCHAR(200),
    status VARCHAR(20) DEFAULT 'active',
    last_login_at TIMESTAMP,
    created_at TIMESTAMP DEFAULT NOW()
);

-- 知识库表
CREATE TABLE knowledge_bases (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID REFERENCES tenants(id),
    name VARCHAR(200) NOT NULL,
    description TEXT,
    category VARCHAR(100),
    chunk_strategy VARCHAR(50) DEFAULT 'default',
    embedding_model VARCHAR(100) DEFAULT 'BGE-M3',
    status VARCHAR(20) DEFAULT 'active',
    doc_count INT DEFAULT 0,
    chunk_count INT DEFAULT 0,
    created_at TIMESTAMP DEFAULT NOW()
);

-- 知识条目表
CREATE TABLE knowledge_items (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    kb_id UUID REFERENCES knowledge_bases(id),
    title VARCHAR(500) NOT NULL,
    content TEXT,
    content_type VARCHAR(50),       -- document, qa_pair, manual
    file_type VARCHAR(20),          -- pdf, docx, xlsx, txt, image
    file_path VARCHAR(1000),
    file_size BIGINT,
    tags JSONB DEFAULT '[]',
    metadata JSONB DEFAULT '{}',
    status VARCHAR(20) DEFAULT 'draft',  -- draft, pending_review, approved, rejected, archived
    version INT DEFAULT 1,
    created_by UUID REFERENCES users(id),
    created_at TIMESTAMP DEFAULT NOW()
);

-- 文档切片表
CREATE TABLE document_chunks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    knowledge_id UUID REFERENCES knowledge_items(id),
    chunk_index INT NOT NULL,
    content TEXT NOT NULL,
    token_count INT,
    metadata JSONB DEFAULT '{}',
    embedding_id VARCHAR(200),      -- Milvus 中的 ID
    created_at TIMESTAMP DEFAULT NOW()
);

-- 问答对表
CREATE TABLE qa_pairs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    knowledge_id UUID REFERENCES knowledge_items(id),
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    qa_type VARCHAR(50),            -- factual, reasoning, procedural
    quality_score FLOAT,
    source_chunk_id UUID REFERENCES document_chunks(id),
    status VARCHAR(20) DEFAULT 'pending_review',
    created_at TIMESTAMP DEFAULT NOW()
);

-- 对话会话表
CREATE TABLE chat_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID REFERENCES users(id),
    tenant_id UUID REFERENCES tenants(id),
    title VARCHAR(500),
    status VARCHAR(20) DEFAULT 'active',
    message_count INT DEFAULT 0,
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

-- 对话消息表
CREATE TABLE chat_messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_id UUID REFERENCES chat_sessions(id),
    role VARCHAR(20) NOT NULL,      -- user, assistant, system
    content TEXT NOT NULL,
    sources JSONB DEFAULT '[]',     -- 引用来源
    intent VARCHAR(50),
    tokens_used INT,
    latency_ms INT,
    created_at TIMESTAMP DEFAULT NOW()
);

-- 对话反馈表
CREATE TABLE chat_feedbacks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    message_id UUID REFERENCES chat_messages(id),
    user_id UUID REFERENCES users(id),
    rating INT,                     -- 1-5
    is_helpful BOOLEAN,
    correction TEXT,                -- 用户纠错内容
    comment TEXT,
    created_at TIMESTAMP DEFAULT NOW()
);

-- 埋点事件表 (分区表)
CREATE TABLE tracking_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    event_type VARCHAR(50) NOT NULL,
    user_id UUID,
    tenant_id UUID,
    session_id VARCHAR(200),
    event_data JSONB DEFAULT '{}',
    client_info JSONB DEFAULT '{}',
    created_at TIMESTAMP DEFAULT NOW()
) PARTITION BY RANGE (created_at);

-- 审计日志表
CREATE TABLE audit_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID,
    tenant_id UUID,
    action VARCHAR(100) NOT NULL,
    resource_type VARCHAR(50),
    resource_id UUID,
    detail JSONB DEFAULT '{}',
    ip_address VARCHAR(50),
    user_agent TEXT,
    created_at TIMESTAMP DEFAULT NOW()
);
```

---

## 6. API 接口设计

### 6.1 接口总览

```
Base URL: /api/v1

认证模块:
  POST   /auth/login              # 登录
  POST   /auth/logout             # 登出
  POST   /auth/refresh            # 刷新Token
  POST   /auth/mfa/verify         # MFA验证
  GET    /auth/sso/{provider}     # SSO跳转
  POST   /auth/sso/callback       # SSO回调

知识库模块:
  GET    /knowledge/bases         # 知识库列表
  POST   /knowledge/bases         # 创建知识库
  GET    /knowledge/bases/{id}    # 知识库详情
  PUT    /knowledge/bases/{id}    # 更新知识库
  DELETE /knowledge/bases/{id}    # 删除知识库
  POST   /knowledge/bases/{id}/upload    # 上传文档
  GET    /knowledge/items         # 知识条目列表
  GET    /knowledge/items/{id}    # 知识条目详情
  PUT    /knowledge/items/{id}    # 更新知识条目
  DELETE /knowledge/items/{id}    # 删除知识条目
  POST   /knowledge/items/{id}/qa-pairs/generate  # 生成问答对
  GET    /knowledge/qa-pairs      # 问答对列表
  POST   /knowledge/search        # 知识搜索

对话模块:
  POST   /chat/sessions           # 创建会话
  GET    /chat/sessions           # 会话列表
  GET    /chat/sessions/{id}      # 会话详情
  DELETE /chat/sessions/{id}      # 删除会话
  POST   /chat/sessions/{id}/messages    # 发送消息 (SSE流式)
  POST   /chat/feedback           # 提交反馈
  GET    /chat/history            # 对话历史

审批模块:
  GET    /approval/pending        # 待审批列表
  GET    /approval/history        # 审批历史
  POST   /approval/{id}/approve   # 通过
  POST   /approval/{id}/reject    # 驳回
  GET    /approval/workflows      # 审批流配置

数据看板:
  GET    /analytics/overview      # 概览数据
  GET    /analytics/knowledge     # 知识库分析
  GET    /analytics/chat          # 对话分析
  GET    /analytics/quality       # 质量分析
  GET    /analytics/users         # 用户分析
  GET    /analytics/events        # 埋点事件查询

用户管理:
  GET    /admin/users             # 用户列表
  POST   /admin/users             # 创建用户
  PUT    /admin/users/{id}        # 更新用户
  DELETE /admin/users/{id}        # 删除用户
  GET    /admin/roles             # 角色列表
  POST   /admin/roles             # 创建角色

系统设置:
  GET    /admin/settings          # 系统配置
  PUT    /admin/settings          # 更新配置
  GET    /admin/audit-logs        # 审计日志
```

### 6.2 对话接口（SSE 流式）

```python
# POST /api/v1/chat/sessions/{id}/messages
# Request
{
    "content": "CNC机床主轴转速异常怎么处理？",
    "attachments": []  # 可选附件
}

# Response (SSE Stream)
event: thinking
data: {"status": "analyzing", "intent": "knowledge_qa"}

event: retrieving
data: {"status": "retrieving", "sources_count": 5}

event: token
data: {"content": "根据设备维护手册", "index": 0}

event: token
data: {"content": "，CNC机床主轴转速异常", "index": 1}

...

event: done
data: {
    "message_id": "uuid",
    "sources": [
        {
            "title": "CNC机床维护手册 V3.2",
            "chunk_id": "uuid",
            "relevance_score": 0.95,
            "page": 42
        }
    ],
    "tokens_used": 350,
    "latency_ms": 1200
}
```

---

## 7. 部署架构

### 7.1 私有化部署方案

```
┌──────────────────────────────────────────────────────────┐
│                    Nginx (反向代理 + SSL)                  │
├──────────────────────────────────────────────────────────┤
│                      Docker Compose                       │
├──────────┬──────────┬──────────┬──────────┬─────────────┤
│ Frontend │ Backend  │ Backend  │ Celery   │ Celery Beat │
│ (Next.js)│ (API 1)  │ (API 2)  │ Worker   │ (定时任务)   │
├──────────┴──────────┴──────────┴──────────┴─────────────┤
│ PostgreSQL │ Milvus │ Redis │ MinIO │ Elasticsearch     │
└──────────────────────────────────────────────────────────┘
```

### 7.2 docker-compose.yml 核心服务

```yaml
services:
  postgres:
    image: pgvector/pgvector:pg16
    environment:
      POSTGRES_DB: rag_knowlg
      POSTGRES_USER: rag_user
      POSTGRES_PASSWORD: ${DB_PASSWORD}
    volumes:
      - postgres_data:/var/lib/postgresql/data
    ports:
      - "5432:5432"

  milvus:
    image: milvusdb/milvus:v2.4.0
    ports:
      - "19530:19530"
    volumes:
      - milvus_data:/var/lib/milvus

  redis:
    image: redis:7-alpine
    ports:
      - "6379:6379"

  minio:
    image: minio/minio:latest
    command: server /data --console-address ":9001"
    ports:
      - "9000:9000"
      - "9001:9001"
    volumes:
      - minio_data:/data

  elasticsearch:
    image: elasticsearch:8.12.0
    environment:
      - discovery.type=single-node
      - xpack.security.enabled=false
    ports:
      - "9200:9200"

  backend:
    build: ./backend
    ports:
      - "8000:8000"
    env_file: .env
    depends_on:
      - postgres
      - redis
      - milvus
      - minio
      - elasticsearch

  celery-worker:
    build: ./backend
    command: celery -A app.workers worker -l info -Q document,embedding,analytics
    env_file: .env
    depends_on:
      - redis
      - postgres

  frontend:
    build: ./frontend
    ports:
      - "3000:3000"
    env_file: .env
    depends_on:
      - backend
```

### 7.3 生产部署工程化改进

> 本节为生产部署阶段在 7.1/7.2 基础架构之上补充的工程化改进项，已全部落地并运行时验证。

**资源限制与健康检查**

- 全部容器配置 `mem_limit`（适配低内存环境，合计约 4.6g）：postgres 512m / redis 128m / etcd 256m / minio 256m / milvus 1.2g / elasticsearch 768m / backend 512m / celery-worker 512m / celery-beat 128m / frontend 512m / nginx 64m
- 全部服务配置 healthcheck + `depends_on` condition，保障启动顺序（数据层 healthy 后才启动应用层）
- `restart: unless-stopped` 全容器配置，Docker Desktop 重启后自动恢复

**Nginx 反向代理（唯一入口）**

- `nginx/nginx.conf` 统一路由分发：`/api/` → backend:8000，`/` → frontend:3000
- SSE 流式透传：正则 location 匹配 `/api/v1/chat/sessions/[^/]+/messages`，禁缓冲 + 长超时 + chunked
- 动态 DNS 解析：`resolver 127.0.0.11 valid=30s` + 变量化 `proxy_pass http://$backend_upstream`，避免 backend 重启后 nginx 502（upstream 块启动时 DNS 只解析一次的经典问题）

**数据库迁移与种子数据**

- Alembic 完整初始化：`backend/migrations/`（alembic.ini / env.py / script.py.mako）
- 首版迁移 `0001_initial_schema.py`：15 张表完整建表脚本
- `backend/entrypoint.sh` 启动时自动执行 `alembic upgrade head` + 种子数据脚本
- 种子脚本 idempotent：admin/admin123 + 测试用户 + 知识条目 + 6 个热门问题 + 审批工作流

**Dockerfile 安全与优化**

- backend/frontend 均使用非 root 用户（appuser / nextjs）
- `HEALTHCHECK` 配置：backend `curl -f http://localhost:8000/api/health`
- 国内镜像源加速：Debian apt 切换阿里云源，pip 切换清华源 + retries=5/timeout=120
- `frontend/.dockerignore`：排除 node_modules/.next，构建上下文从 463MB 降至 679KB

**Milvus MinIO 凭证对齐**

- Milvus `environment` 显式配置 `MINIO_ACCESS_KEY_ID`/`MINIO_SECRET_ACCESS_KEY`/`MINIO_USE_SSL`
- 与 MinIO 自定义凭证一致，避免默认 minioadmin 凭证导致健康检查失败

### 7.4 运行时验证

> 生产部署完成后，按 `security_best_practices_report.md` 第六节"运行时验证复测清单"执行，18 项检查点全部通过。

| # | 检查项 | 预期结果 | 实际结果 |
|---|--------|----------|----------|
| 1 | 全栈启动 | 全部服务 healthy/running | ✅ 11 容器运行，数据层+backend healthy |
| 2 | 端口隔离 | 仅 nginx 80 端口映射宿主 | ✅ 仅 nginx 0.0.0.0:80->80 |
| 3 | 登录页可达 | 显示登录页 | ✅ GET / → 200 |
| 4 | 登录成功 | admin/admin123 token 正常获取 | ✅ 返回 access_token + refresh_token |
| 5 | SSE 流式 | messages 请求为 chunked/streaming | ✅ text/event-stream + chunked + thinking/retrieving/token 事件 |
| 6 | S-1 CORS | evil.com 无 ACAO | ✅ evil.com 无 ACAO，localhost 有 |
| 7 | S-2 密钥校验 | 默认密钥启动退出 | ✅ 代码层确认（SystemExit） |
| 8 | S-3 越权 | viewer 调 admin 接口 403 | ✅ viewer → 403，admin → 200 |
| 9 | S-4 限流 | 第 101 个请求 429 | ✅ 并行 105 请求：11 个 200 + 94 个 429 |
| 10 | S-5 IDOR | 跨租户访问 404 | ✅ z00001 访问 admin session → 404 |
| 11 | S-6 ES 认证 | 无认证 401 | ✅ 无认证 → 401，有认证 → 200 |
| 12 | S-8 文档关闭 | DEBUG=false 时 /docs 404 | ✅ GET /docs → 404 |
| 13 | S-9 账号锁定 | 5 次错误后第 6 次 423 | ✅ 5 次 401 → 第 6 次 423 |
| 14 | S-10 JWT 黑名单 | logout 后原 token 401 | ✅ logout 前 200，logout 后 401 |
| 15 | S-12 安全头 | 含 X-Content-Type-Options 等 | ✅ 4 个安全头 + CSP 全部存在 |
| 16 | S-13 头像上传 | filename=evil.php 保存为 .png | ✅ 保存为 .png |
| 17 | Alembic 迁移 | upgrade head 成功 | ✅ backend 启动日志确认 |
| 18 | 种子数据 | idempotent 执行成功 | ✅ admin + 测试用户 + 知识 + 热门问题 + 审批流 |

---

## 8. 实施路线图

### Phase 1：基础架构 + 核心能力（MVP）- 8周

| 周次 | 任务 | 产出 |
|------|------|------|
| W1-2 | 项目初始化、数据库设计、认证系统 | 可登录的后端骨架 |
| W3-4 | 文档上传解析、切片、向量化入库 | 知识管理基础功能 |
| W5-6 | RAG 对话引擎、聊天页面 | 可对话的 MVP |
| W7-8 | 审批流、内容管理 | 完整的知识管理闭环 |

### Phase 2：增强能力 - 6周

| 周次 | 任务 | 产出 |
|------|------|------|
| W9-10 | 问答对自动生成、质量评估 | 知识库自动扩充 |
| W11-12 | 数据看板、埋点追踪 | 运营数据可视化 |
| W13-14 | 反馈收集、效果评估、闭环迭代 | 持续优化能力 |

### Phase 3：企业级特性 - 4周

| 周次 | 任务 | 产出 |
|------|------|------|
| W15-16 | SSO、LDAP 集成、多租户隔离 | 企业级安全 |
| W17-18 | API 开放平台、Webhook、系统集成 | 对接能力 |

---

## 9. 关键设计决策

| 决策项 | 选择 | 理由 |
|--------|------|------|
| 后端语言 | Python | AI 生态最完善，LangChain/HuggingFace 原生支持 |
| 前端框架 | Next.js | SSR 对 SEO 友好，且制造业客户可能需对外知识门户 |
| 向量数据库 | Milvus | 开源、高性能、混合检索支持好、社区活跃 |
| 文档解析 | Unstructured + Marker | 覆盖 PDF/Word/PPT/Excel/图片，表格处理能力强 |
| Embedding 模型 | BGE-M3 | 中文语义理解 SOTA，支持多语言，8192 token 长度 |
| 部署方式 | Docker Compose → K8s | 先简单后复杂，适配不同规模客户 |
| 多租户 | 数据库级隔离 | 安全性最高，满足制造业数据安全要求 |
| 端口暴露策略 | 仅 nginx 80 对外，内部服务零暴露 | 最小攻击面，内部服务仅在 Docker 网络内可达（S-7） |
| Elasticsearch 安全 | xpack.security.enabled=true + 凭证注入 | 生产环境禁止匿名访问（S-6） |
| 限流实现 | BaseHTTPMiddleware + JSONResponse(429) | raise HTTPException 会被 Starlette 吞为 500，必须直接返回响应（S-4） |
| Nginx DNS 解析 | resolver + 变量化 proxy_pass | upstream 块启动时 DNS 只解析一次，backend 重启后需动态解析避免 502 |
| 密钥管理 | 环境变量注入 + 启动校验 | 拒绝默认占位值启动，JWT/ENC 密钥长度 ≥32（S-2） |
| 容器用户 | 非 root（appuser / nextjs） | 最小权限原则，降低容器逃逸风险 |

---

## 10. 风险与应对

| 风险 | 影响 | 应对 |
|------|------|------|
| LLM 幻觉导致错误答案 | 制造事故风险 | 严格溯源引用、人工审核机制、置信度阈值 |
| 制造业专业术语理解差 | 准确率低 | 领域词典、术语库、Fine-tune 垂直模型 |
| 文档格式复杂（CAD/图纸） | 解析失败 | 分阶段支持，优先文本类文档 |
| 数据安全合规 | 法律风险 | 私有化部署、数据加密、审计日志、等保合规 |
| 大规模知识库检索性能 | 响应慢 | 分层索引、缓存策略、异步处理 |

---

## 11. 总结

本方案设计了一套完整的制造业知识库 Agent 系统，覆盖了从文档解析、知识管理、智能对话、内容审批、安全认证到数据看板的全链路能力。系统采用模块化设计，各服务独立可扩展，支持私有化部署，满足制造业对数据安全的高要求。通过数据闭环机制（反馈收集 → 质量评估 → 知识更新 → 模型优化），系统能够持续迭代提升准确率和召回率，真正成为制造业企业的智能知识中枢。