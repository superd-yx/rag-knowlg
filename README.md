# 企业智能助手

基于 RAG（Retrieval-Augmented Generation）架构的企业智能知识库对话系统，融合向量/关键词/知识图谱三路混合检索与本地 LLM 推理，提供低延迟、可追溯的知识问答服务。支持文档解析、智能对话、内容审批、Agent 编排、运维管控全链路能力，部署于 Linux 服务器，单机生产运行。

## 功能特性

### 智能对话

- **SSE 流式问答**：首 token 快速返回，支持多轮对话

- **附件问答**：上传文档（9 种格式：TXT/CSV/JSON/MD/PDF/DOCX/DOC/XLSX/XLS，单文件 ≤10MB）→ 服务端解析（截断 50000 字符）→ 作为独立上下文送入 LLM

- **附件转知识库**：临时附件一键提交审批入库

- **意图识别**：两级分类（规则匹配 <5ms + LLM 兜底 \~180ms），区分知识问答/闲聊/数据查询/计算推理

- **查询改写**：多轮对话场景自动改写 query，与 embedding 并行执行

- **引用追溯**：展示 chunk 内容、相关度百分比、行号区间

- **反馈机制**：点赞/点踩 + 意见收集

- **热门问题**：Redis 缓存 6 个热门问题，管理员可手动修改（manual）或自动排序（auto）两种策略，运维配置中心可视化管理

- **引用历史对话**：支持引用历史 user/assistant 消息作为上下文继续提问

- **会话管理**：会话历史按时间分组（今天/昨天/7 天内/更早）、置顶/重命名/批量管理，新建会话按钮置顶展示

- **技能调用**：对话搜索框输入 `/` 触发技能选择器，选择后输入框显示紫色技能块；支持 `/技能名 任务内容` 文本命令；有技能+知识条目或附件时允许空输入直接执行

- **Agent 调用**：对话中可直接调用 Agent 市场模板执行多步骤任务（流式 SSE）

### RAG 检索引擎

- **三路混合检索**：Milvus 向量检索 + Elasticsearch BM25 关键词检索 + Neo4j 知识图谱检索，并行执行

- **RRF 融合**：Reciprocal Rank Fusion 合并多路召回（k=60，QA chunk 加权 boost=1.3）

- **BGE-Reranker 重排序**：CPU CrossEncoder 精排，降级为关键词匹配

- **阈值过滤**：relevance\_score < 0.65 丢弃，抑制 LLM 幻觉

- **全链路降级**：任一检索路失败不阻塞主流程

- **密级权限过滤**：检索时传入 user\_context（KB 成员资格 Redis 缓存 5min），按密级过滤 chunk；super\_admin 返回通配符跳过过滤；全过滤时返回专用兜底话术

- **权限隔离缓存**：精确缓存/语义缓存/负缓存均含权限维度；super\_admin/admin 共享 `role:admin` 缓存；普通用户按 KB 成员资格隔离（`role:user|kb:{hash}`）；权限过滤场景不写负缓存

### 知识管理

- **文档处理流水线**：上传 → 解析 → 切片 → BGE-M3 向量化 → Milvus/ES 双写（Celery 异步，全程幂等）

- **QA 对自动生成**：7 个规则 Extractor（参数/定义/步骤/列表/因果/对比/条件型）+ LLM 兜底，无需人工标注

- **知识库管理**：CRUD + 成员管理（kb\_admin/kb\_editor/kb\_viewer 三角色）

- **4 级密级管控**：public（外部公开）/ internal（内部公开）/ confidential（机密）/ secret（绝密）

- **版本管理**：修改自动创建快照，支持差异对比（unified\_diff）与回滚

- **批量上传**：单次最多 50 个文件，前端自动分批串行调用（2 分钟超时），实时显示进度与错误；支持跳过审批直接入库

- **知识搜索**：支持按标题、内容模糊搜索，也支持直接输入条目 ID（UUID）精确查找；返回结果附带所属知识库名称

### 技能市场

- **技能模板**：6 个系统预置模板（文档总结/知识问答/数据分析/流程引导/翻译/其他），支持自定义创建

- **技能管理**：从模板创建或自定义技能，支持私有/共享/市场三种可见范围，绑定知识库与 RAG 开关

- **技能执行**：Jinja2 模板渲染 prompt，支持附件文本和知识条目内容作为上下文段注入；执行历史可追溯

- **对话集成**：智能对话搜索框输入 `/` 触发技能选择器；输入 `#` 引用知识条目；技能+知识条目+附件可组合使用

- **参数化调用**：技能 prompt 模板支持参数化，UI 表单动态生成输入项

### Agent 市场

- **Agent 模板**：模板 CRUD、市场发布/下架、复制、评分与收藏

- **任务类型**：可配置任务类型（含编排），用于 Agent 自动规划

- **成员管理**：模板成员角色（owner/admin > read/modify/execute），支持全局管理员

- **自动规划**：输入任务自动拆解为多步骤执行计划（auto-plan）

- **执行引擎**：流式 SSE 执行、步骤级进度与取消/重试、会话对比（多方案并行）

- **定时调度**：Agent 定时任务（schedules）与运行统计

### 审批工作流

- **多级审批**：初审 → 复审 → 发布，支持自定义工作流

- **转审 / 撤回**：审批人转交他人处理，提交人主动撤回

- **自动四项检查**：敏感词检测 / 质量评分 / 格式校验 / 合规检查

- **异步联动**：审批通过自动触发向量化 + 知识图谱构建

### 答案缓存

- **精确缓存**：Redis SHA256(query+fingerprint+permission\_key)，O(1) 查找，知识库变更自动失效

- **语义缓存**：pgvector KNN 余弦相似度 ≥0.95，租户级阈值可配置

- **负缓存**：RAG 召回为空时标记，抑制热点 miss 雪崩

- **附件/引用查询跳过缓存**：带附件或引用历史消息的查询完全跳过缓存（精确/语义/负缓存），直接走 RAG 检索

- **权限隔离**：缓存键含权限维度，不同权限用户查询同一问题隔离缓存

### 全局搜索与通知

- **全局搜索**：统一检索知识库/技能/Agent/审批等模块，聚合结果展示

- **通知中心**：未读数徽标、已读/全部已读、审批类通知实时推送（含审批 ID/类型/知识条目 ID）

### 运维管控

- **监控总览**：系统监控（overview/system/resources）、服务状态与服务日志、拓扑图、Grafana 仪表盘入口、AI 诊断报告

- **监控面板**：自定义监控面板（monitor-panels CRUD），图表可视化

- **事件管理**：事件（incidents）创建/更新/关闭、时间线、统计

- **告警中心**：告警列表/详情/手动消除、告警历史、测试告警

- **日志搜索**：服务日志检索（logs/search）

- **CI/CD 流水线**：构建记录查看/重跑、部署触发、部署历史

- **自动化测试**：触发 pytest/vitest、通过率趋势、测试用例管理（CRUD + 批量执行 + 导入导出）

- **审计日志**：双写 DB + Redis pubsub 实时推送，4 类异常检测（失败率突增/IP集中/频率突增/非工作时间），操作回放，合规报表，日志留存与归档（retention/archive）

- **链路追踪**：13 节点链路（会话校验/意图识别/缓存查询/查询改写/embedding/三路检索/重排/RAG汇总/LLM生成/持久化），流程图可视化 + 失败节点 AI 诊断

- **配置中心**：监控配置、流水线配置、Prompt 配置（编辑/预览/重置）

- **备份管理**：PostgreSQL 全量备份（plain SQL 或压缩快照 `-F c`）、MinIO 对象存储备份（tar.gz）、手动/定时备份（可配置时间与周期）、备份进度与耗时、备份保留策略；支持一键恢复（pg\_restore/psql、MinIO 回传），恢复后可重建 Milvus/ES 向量与 Neo4j 知识图谱

### 安全合规

- **JWT + RBAC**：7 角色（super\_admin/admin/knowledge\_manager/approver/editor/viewer/api\_user）× 15 权限码

- **注册注入防护**：注册接口对 role/tenant 字段校验清洗，阻断客户端越权提权为任意角色 / 租户

- **全局搜索鉴权**：全局搜索强制登录鉴权 + 租户数据隔离 + 敏感字段脱敏，防止跨租户数据与用户信息泄露

- **接口权限收紧**：KB 字段更新、API 凭证管理、通知接口按最小权限收紧；删除仅限 kb\_admin 及以上，高密级删除转审批

- **多认证方式**：MFA（TOTP）/ SSO（SAML）/ LDAP/AD，登录锁定（5 次失败锁 15 分钟）

- **字段级加密**：AES-256-GCM 加密敏感字段，失败降级

- **敏感数据脱敏**：自动识别脱敏手机/身份证/邮箱/银行卡

- **租户隔离**：数据层 tenant\_id 过滤，语义缓存严格租户隔离

- **限流**：滑动窗口，按路径前缀差异化配置

### 数据治理工作台

- **双主线治理**：QA 治理线（加工确认 → 置信度拆解与阈值 → 处置留痕 → 成效度量）+ 文档治理线（准入 → 加工 → 发布 → 复核 → 过期 → 淘汰）

- **统一加工确认队列**：聚合流水线 QA 待确认、文档级问题项与图谱确认项；支持五维置信度拆解、证据追溯、批量与就地编辑后确认

- **确认链路分流**：常规项走治理确认；高密级 / 低置信 / 跨文档冲突等高风险项自动转 `ApprovalRequest` 审批兜底

- **文档级质量评估**：完整性 / 规范性 / 时效性 / 一致性 / 可检索性五维度加权评分，问题项可定位到段落或规则（与段落级校验分层）

- **加工流水线可恢复**：新增「待人工确认」「发布中」状态，支持步骤级重试与断点续跑；冲突检测结果落库

- **治理成效度量**：加工自动化率、低置信拦截率、人工确认节省工时、文档质量合格率、复核及时率、过期文档占比、反馈回流闭环率、处置平均时效，共 8 项指标统一口径输出

- **图谱探查**：按跳距分层的邻域可视化、实体详情、路径高亮、图谱健康度、低置信关系一键转确认队列

- **QA 质量硬门禁（faithfulness）**：生成答案按忠实度门禁分层——<0.4 直接丢弃、0.4~0.7 压分并转待人工确认、≥0.7 正常放行；答案自动标注来源知识条目（knowledge\_title/kb\_id/source\_run\_id），仅对新建生成生效

- **QA 可配置质量评估**：qa\_quality 规则支持低置信阈值 / 达标阈值 / 答案最短长度 / 问题最长长度 / 去重归一键 / 答案须含来源切片 / 类别过滤，违规自动扣分并触发待确认

- **内容安全前置扫描**：上传 / 导入入口对内容文本做轻量扫描（敏感词 / 乱码 / 超短无效 / 疑似重复），命中即拒绝入库或转人工复核，防止污染向量库

- **负面反馈联动**：用户点踩自动标记关联知识条目待复核（needs\_review + review\_status=pending），人工可回退 / 下架污染内容

- **文档质量自愈**：向量化完成后自动重算 DocumentQuality，陈旧质量数据巡检清理（scripts/cleanup\_stale\_doc\_quality.py）

- **删除审批门禁**：知识删除仅限 kb\_admin 及以上；高密级删除自动转审批（新增 kb\_deletion 审批类型）；未审批条目不可生成 QA 或派发加工

> 详细的功能介绍、使用方式与设计取舍见 [docs/治理工作台使用说明.md](docs/治理工作台使用说明.md)

## 技术栈

| 层级        | 技术                                                          |
| --------- | ----------------------------------------------------------- |
| 后端框架      | Python FastAPI + SQLAlchemy 2.0 (async) + Pydantic v2       |
| 前端框架      | Next.js 14 (App Router) + React 18 + Ant Design 5 + Zustand |
| LLM       | Qwen2.5-1.5B（Q4 量化，Ollama 部署）+ LangChain                    |
| Embedding | BGE-M3（CPU，1024 维）                                          |
| Reranker  | BGE-Reranker-Base（CPU CrossEncoder）                         |
| 向量数据库     | Milvus 2.4（IVF\_FLAT + L2）                                  |
| 搜索引擎      | Elasticsearch 8.12（ik\_max\_word / ik\_smart 中文分词）          |
| 知识图谱      | Neo4j 5.20（Community + APOC）                                |
| 关系数据库     | PostgreSQL 16 + pgvector                                    |
| 缓存        | Redis 7                                                     |
| 对象存储      | MinIO                                                       |
| 异步任务      | Celery + Redis（document/embedding/analytics 队列，含定时任务）       |
| 监控        | Prometheus + Grafana + Alertmanager                         |
| 部署        | Docker Compose（15+ 服务，Nginx 反向代理）                           |
| 认证        | JWT + RBAC + MFA + SSO/SAML + LDAP                          |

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

| 角色    | 用户名   | 密码       |
| ----- | ----- | -------- |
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
│   │   │   ├── agent.py        # Agent 接口（模板/市场/执行/调度/会话对比）
│   │   │   ├── analytics.py    # 数据看板接口
│   │   │   ├── admin.py        # 管理接口
│   │   │   ├── ops.py          # 运维管控接口（监控/告警/事件/备份/CI-CD/审计/追踪）
│   │   │   ├── search.py       # 全局搜索接口
│   │   │   └── notification.py # 通知中心接口
│   │   ├── core/               # 核心模块
│   │   │   ├── config.py       # 配置管理
│   │   │   ├── database.py     # 数据库连接
│   │   │   ├── security.py     # 安全认证（JWT/RBAC/MFA/SSO/LDAP）
│   │   │   └── data_security.py # 数据安全（加密/脱敏/审计）
│   │   ├── models/             # 数据模型（user/knowledge/chat/approval/audit/ops/agent/skill/pipeline/qa/governance）
│   │   ├── schemas/            # Pydantic 校验
│   │   ├── middleware/         # 中间件（审计/认证/限流）
│   │   ├── rag/                # RAG 引擎
│   │   │   ├── retriever.py    # 混合检索器（向量+关键词+图谱+权限过滤）
│   │   │   ├── generator.py    # LLM 生成器（流式/闲聊/附件）
│   │   │   ├── skill_engine.py # 技能执行引擎（Jinja2 模板 + 上下文注入）
│   │   │   ├── agent_engine.py # Agent 执行引擎（步骤编排/流式）
│   │   │   ├── intent.py       # 意图识别（规则+LLM）
│   │   │   ├── embedding.py    # BGE-M3 嵌入
│   │   │   ├── reranker.py     # BGE-Reranker 重排
│   │   │   ├── query_rewrite.py # 查询改写
│   │   │   ├── qa_generator.py # QA 对生成（7 Extractor + LLM + 忠实度门禁）
│   │   │   ├── pipeline/       # 加工流水线（validate/cleaner/extractor/qa_gen/conflict_detector/run_state/confidence）
│   │   │   ├── attr_normalizer.py / device_spec_extractor.py / table_utils.py  # 属性归一化/设备规格抽取/表格工具
│   │   │   ├── evaluation.py   # 评测（eval_accuracy 准确率评测）
│   │   │   └── vision.py / ocr.py / text_to_sql.py / external_adapter.py  # 多模态/数据源集成
│   │   ├── services/           # 业务服务
│   │   │   ├── governance.py / review_queue.py / review_actions.py  # 治理工作台服务
│   │   │   ├── document_lifecycle.py / doc_quality.py / qa_quality.py  # 文档生命周期/质量评估
│   │   │   ├── content_scanner.py  # 内容安全前置扫描（敏感词/乱码/重复）
│   │   │   ├── evidence.py / lineage.py / approval_fallback.py  # 证据链/血缘/审批兜底
│   │   │   ├── classifier.py / audit_classification.py  # 分类分级/审计分类
│   │   │   └── permission_cache.py / output_protection.py / vault.py  # 权限缓存/输出保护/密件
│   │   └── workers/            # Celery 异步任务（document/embedding/analytics + 定时任务）
│   │       ├── backup_task.py  # 备份/恢复任务（PG + MinIO + 派生数据重建）
│   │       ├── graph_builder.py # 知识图谱构建/全量重建
│   │       ├── agent_scheduler.py # Agent 定时调度
│   │       ├── feedback_task.py # 负面反馈联动待复核
│   │       ├── expiry_task.py  # 生命周期到期/逾期扫描
│   │       ├── pipeline_tasks.py / governance_tasks.py / doc_governance_tasks.py  # 加工流水线与治理任务
│   │       └── ...             # 审批超时/审计/热门问题/指标采集等
│   ├── migrations/             # Alembic 数据库迁移（77 个版本）
│   ├── scripts/                # 运维脚本（ES IK 重建/向量化/审计种子数据）
│   └── tests/                  # 测试（unit/integration/benchmark/api）
├── frontend/                   # 前端服务
│   └── src/
│       ├── app/                # 页面路由
│       │   ├── chat/           # 智能对话
│       │   ├── knowledge/      # 知识管理
│       │   ├── skill-market/   # 技能市场（市场/我的技能/模板/执行历史）
│       │   ├── agent-market/   # Agent 市场（模板/执行/调度/任务类型）
│       │   ├── approval/       # 审批工作台
│       │   ├── analytics/      # 数据看板
│       │   ├── governance/     # 数据治理工作台（文档/QA/流水线/加工确认/图谱探查/血缘/规则/连接器/审计/成效）
│       │   ├── admin/          # 系统管理
│       │   ├── security/       # 安全中心
│       │   ├── settings/       # 个人设置
│       │   ├── profile/        # 个人中心
│       │   └── ops/            # 运维管控（监控/告警/事件/备份/流水线/测试/审计/追踪/配置/日志）
│       ├── components/         # 组件
│       │   ├── chat/           # 对话组件（ChatInputBar/MessageList/SessionList/SourceDrawer/HotQuestions）
│       │   ├── knowledge/      # 知识管理组件（含批量上传/版本对比）
│       │   ├── approval/       # 审批组件
│       │   ├── ops/            # 运维组件（追踪流程图/诊断）
│       │   ├── common/         # 通用组件（全局搜索/通知中心/成员权限）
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

