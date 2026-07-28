# 企业智能知识库对话系统

基于 RAG（Retrieval-Augmented Generation）架构的企业智能知识库对话系统，融合向量/关键词/知识图谱三路混合检索与本地 LLM 推理，提供低延迟、可追溯的知识问答服务。支持文档解析、智能对话、内容审批、运维管控全链路能力，部署于 Linux 服务器，单机生产运行。

## 功能特性

### 智能对话
- **SSE 流式问答**：首 token 快速返回，支持多轮对话
- **附件问答**：上传文档（9 种格式：TXT/CSV/JSON/MD/PDF/DOCX/DOC/XLSX/XLS，单文件 ≤10MB）→ 服务端解析（截断 50000 字符）→ 作为独立上下文送入 LLM
- **附件转知识库**：临时附件一键提交审批入库
- **意图识别**：两级分类（规则匹配 <5ms + LLM 兜底 ~180ms），区分知识问答/闲聊/数据查询/计算推理
- **查询改写**：多轮对话场景自动改写 query，与 embedding 并行执行
- **引用追溯**：展示 chunk 内容、相关度百分比、行号区间
- **反馈机制**：点赞/点踩 + 意见收集
- **热门问题**：Redis 缓存 6 个热门问题，管理员可手动修改（manual）或自动排序（auto）两种策略，运维配置中心可视化管理
- **引用历史对话**：支持引用历史 user/assistant 消息作为上下文继续提问
- **技能调用**：对话搜索框输入 `/` 触发技能选择器，选择后输入框显示紫色技能块；支持 `/技能名 任务内容` 文本命令；有技能+知识条目或附件时允许空输入直接执行

### RAG 检索引擎
- **三路混合检索**：Milvus 向量检索 + Elasticsearch BM25 关键词检索 + Neo4j 知识图谱检索，并行执行
- **RRF 融合**：Reciprocal Rank Fusion 合并多路召回（k=60，QA chunk 加权 boost=1.3）
- **BGE-Reranker 重排序**：CPU CrossEncoder 精排，降级为关键词匹配
- **阈值过滤**：relevance_score < 0.65 丢弃，抑制 LLM 幻觉
- **全链路降级**：任一检索路失败不阻塞主流程
- **密级权限过滤**：检索时传入 user_context（KB 成员资格 Redis 缓存 5min），按密级过滤 chunk；super_admin 返回通配符跳过过滤；全过滤时返回专用兜底话术
- **权限隔离缓存**：精确缓存/语义缓存/负缓存均含权限维度；super_admin/admin 共享 `role:admin` 缓存；普通用户按 KB 成员资格隔离（`role:user|kb:{hash}`）；权限过滤场景不写负缓存

### 知识管理
- **文档处理流水线**：上传 → 解析 → 切片 → BGE-M3 向量化 → Milvus/ES 双写（Celery 异步，全程幂等）
- **QA 对自动生成**：7 个规则 Extractor（参数/定义/步骤/列表/因果/对比/条件型）+ LLM 兜底，无需人工标注
- **知识库管理**：CRUD + 成员管理（kb_admin/kb_editor/kb_viewer 三角色）
- **4 级密级管控**：public（外部公开）/ internal（内部公开）/ confidential（机密）/ secret（绝密）
- **版本管理**：修改自动创建快照，支持差异对比（unified_diff）与回滚
- **批量上传**：单次最多 50 个文件，前端自动分批串行调用（2 分钟超时），实时显示进度与错误；支持跳过审批直接入库
- **知识搜索**：支持按标题、内容模糊搜索，也支持直接输入条目 ID（UUID）精确查找；返回结果附带所属知识库名称

### 技能市场
- **技能模板**：6 个系统预置模板（文档总结/知识问答/数据分析/流程引导/翻译/其他），支持自定义创建
- **技能管理**：从模板创建或自定义技能，支持私有/共享/市场三种可见范围，绑定知识库与 RAG 开关
- **技能执行**：Jinja2 模板渲染 prompt，支持附件文本和知识条目内容作为上下文段注入；执行历史可追溯
- **对话集成**：智能对话搜索框输入 `/` 触发技能选择器；输入 `#` 引用知识条目；技能+知识条目+附件可组合使用
- **参数化调用**：技能 prompt 模板支持参数化，UI 表单动态生成输入项

### 审批工作流
- **多级审批**：初审 → 复审 → 发布，支持自定义工作流
- **转审 / 撤回**：审批人转交他人处理，提交人主动撤回
- **自动四项检查**：敏感词检测 / 质量评分 / 格式校验 / 合规检查
- **异步联动**：审批通过自动触发向量化 + 知识图谱构建

### 答案缓存
- **精确缓存**：Redis SHA256(query+fingerprint+permission_key)，O(1) 查找，知识库变更自动失效
- **语义缓存**：pgvector KNN 余弦相似度 ≥0.95，租户级阈值可配置
- **负缓存**：RAG 召回为空时标记，抑制热点 miss 雪崩
- **附件/引用查询跳过缓存**：带附件或引用历史消息的查询完全跳过缓存（精确/语义/负缓存），直接走 RAG 检索
- **权限隔离**：缓存键含权限维度，不同权限用户查询同一问题隔离缓存

### 运维管控
- **13 节点链路追踪**：会话校验/意图识别/缓存查询/查询改写/embedding/三路检索/重排/RAG汇总/LLM生成/持久化，流程图可视化 + 失败节点 AI 诊断
- **Prometheus + Grafana 监控**：6 个仪表盘（API 概览/缓存性能/TTFT 分析/PostgreSQL/Redis/资源使用）
- **13 条告警规则**：TTFT/错误率/服务可用性/资源/Celery 积压等，邮件分级路由
- **CI/CD 流水线**：构建记录查看/重跑、部署触发、部署历史
- **自动化测试**：触发 pytest/vitest、通过率趋势、测试用例管理（CRUD + 批量执行 + 导入导出）
- **审计日志**：双写 DB + Redis pubsub 实时推送，4 类异常检测（失败率突增/IP集中/频率突增/非工作时间），操作回放，合规报表

### 安全合规
- **JWT + RBAC**：7 角色（super_admin/admin/knowledge_manager/approver/editor/viewer/api_user）× 15 权限码
- **多认证方式**：MFA（TOTP）/ SSO（SAML）/ LDAP/AD，登录锁定（5 次失败锁 15 分钟）
- **字段级加密**：AES-256-GCM 加密敏感字段，失败降级
- **敏感数据脱敏**：自动识别脱敏手机/身份证/邮箱/银行卡
- **租户隔离**：数据层 tenant_id 过滤，语义缓存严格租户隔离
- **限流**：滑动窗口，按路径前缀差异化配置

## 技术栈

| 层级 | 技术 |
|------|------|
| 后端框架 | Python FastAPI + SQLAlchemy 2.0 (async) + Pydantic v2 |
| 前端框架 | Next.js 14 (App Router) + React 18 + Ant Design 5 + Zustand |
| LLM | Qwen2.5-1.5B（Q4 量化，Ollama 部署）+ LangChain |
| Embedding | BGE-M3（CPU，1024 维）|
| Reranker | BGE-Reranker-Base（CPU CrossEncoder）|
| 向量数据库 | Milvus 2.4（IVF_FLAT + L2）|
| 搜索引擎 | Elasticsearch 8.12（ik_max_word / ik_smart 中文分词）|
| 知识图谱 | Neo4j 5.20（Community + APOC）|
| 关系数据库 | PostgreSQL 16 + pgvector |
| 缓存 | Redis 7 |
| 对象存储 | MinIO |
| 异步任务 | Celery + Redis（document/embedding/analytics 三队列）|
| 监控 | Prometheus + Grafana + Alertmanager |
| 部署 | Docker Compose（15+ 服务，Nginx 反向代理）|
| 认证 | JWT + RBAC + MFA + SSO/SAML + LDAP |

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
# 前端: http://localhost
# 后端 API: http://localhost/api/docs
# Grafana: http://localhost/grafana/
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
│   │   │   ├── auth.py         # 认证接口（JWT/MFA/SSO/LDAP）
│   │   │   ├── chat.py         # 对话接口（SSE 流式 + 13 节点追踪 + 技能调用）
│   │   │   ├── knowledge.py    # 知识库接口（密级/版本/成员/批量上传/搜索）
│   │   │   ├── approval.py     # 审批接口（多级/转审/撤回）
│   │   │   ├── skill.py        # 技能市场接口（模板/技能/执行历史）
│   │   │   ├── analytics.py    # 数据看板接口
│   │   │   ├── admin.py        # 管理接口
│   │   │   └── ops.py          # 运维管控接口（监控/CI/CD/审计/追踪）
│   │   ├── core/               # 核心模块
│   │   │   ├── config.py       # 配置管理
│   │   │   ├── database.py     # 数据库连接
│   │   │   ├── security.py     # 安全认证（JWT/RBAC/MFA/SSO/LDAP）
│   │   │   └── data_security.py # 数据安全（加密/脱敏/审计）
│   │   ├── models/             # 数据模型
│   │   │   └── skill.py        # 技能市场数据模型
│   │   ├── schemas/            # Pydantic 校验
│   │   ├── middleware/         # 中间件（审计/认证/限流）
│   │   ├── rag/                # RAG 引擎
│   │   │   ├── retriever.py    # 混合检索器（向量+关键词+图谱+权限过滤）
│   │   │   ├── generator.py    # LLM 生成器（流式/闲聊/附件）
│   │   │   ├── skill_engine.py # 技能执行引擎（Jinja2 模板 + 上下文注入）
│   │   │   ├── intent.py       # 意图识别（规则+LLM）
│   │   │   ├── embedding.py    # BGE-M3 嵌入
│   │   │   ├── reranker.py     # BGE-Reranker 重排
│   │   │   ├── query_rewrite.py # 查询改写
│   │   │   └── qa_generator.py # QA 对生成（7 Extractor + LLM）
│   │   └── workers/            # Celery 异步任务
│   ├── migrations/             # Alembic 数据库迁移（21 个版本）
│   └── tests/                  # 测试（unit/integration/benchmark）
├── frontend/                   # 前端服务
│   └── src/
│       ├── app/                # 页面路由
│       │   ├── chat/           # 智能对话
│       │   ├── knowledge/      # 知识管理
│       │   ├── skill-market/   # 技能市场（市场/我的技能/模板/执行历史）
│       │   ├── approval/       # 审批工作台
│       │   ├── analytics/      # 数据看板
│       │   ├── admin/          # 系统管理
│       │   └── ops/            # 运维管控（监控/流水线/测试/审计/追踪/配置）
│       ├── components/         # 组件
│       │   ├── chat/           # 对话组件（ChatInputBar/MessageList/SessionList/SourceDrawer）
│       │   ├── knowledge/      # 知识管理组件（含批量上传）
│       │   ├── approval/       # 审批组件
│       │   ├── ops/            # 运维组件（追踪流程图/诊断）
│       │   └── charts/         # 图表组件
│       ├── services/           # API 服务层 + SSE 客户端
│       ├── stores/             # Zustand 状态管理
│       └── types/              # TypeScript 类型定义
├── nginx/                      # Nginx 反向代理配置
├── monitoring/                 # Prometheus + Grafana + Alertmanager
├── elasticsearch/              # ES 自构建镜像（+ik 中文分词插件）
├── scripts/seed_data.py        # 种子数据脚本
├── docker-compose.yml          # Docker 编排（15+ 服务）
├── docs/                       # 设计文档
└── .env.example                # 环境变量模板
```

## 种子数据

预设 5 条企业知识：

1. CNC 数控机床日常维护规程
2. SMT 贴片机操作规范
3. 注塑成型工艺参数标准
4. 设备故障诊断与维修流程
5. 企业安全生产规范

