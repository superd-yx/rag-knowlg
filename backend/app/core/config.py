"""
应用配置管理
"""

from pydantic import field_validator
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # 应用
    APP_NAME: str = "企业知识库Agent"
    DEBUG: bool = False
    LOG_LEVEL: str = "INFO"

    # 跨域允许来源 (CORS) - 环境变量须用 JSON 数组格式, 例如: ["http://localhost","https://kb.example.com"]
    # .env 文件中写: CORS_ALLOWED_ORIGINS=["http://localhost"]
    CORS_ALLOWED_ORIGINS: list[str] = []

    @field_validator("CORS_ALLOWED_ORIGINS", mode="before")
    @classmethod
    def parse_cors_origins(cls, v):
        """支持 JSON 数组(来自环境变量) 或 逗号分隔字符串(来自 .env 默认值) 两种格式"""
        if isinstance(v, str):
            v = v.strip()
            if v.startswith("["):
                import json
                try:
                    return json.loads(v)
                except Exception:
                    pass
            return [origin.strip() for origin in v.split(",") if origin.strip()]
        return v

    # 登录安全策略
    LOGIN_MAX_FAILURES: int = 5
    LOGIN_LOCK_MINUTES: int = 15
    PASSWORD_MIN_LENGTH: int = 8

    # 速率限制 (每分钟每 IP 请求数)
    RATE_LIMIT_GLOBAL: int = 100
    RATE_LIMIT_LOGIN: int = 10
    RATE_LIMIT_BATCH_UPLOAD: int = 10  # B6: 批量上传接口限流（单请求含50文件，1000文档仅需20请求）
    # B: 按 HTTP 方法拆分独立限流桶。
    # 读方法(GET/HEAD/OPTIONS)承载页面加载/列表/统计等高频请求，单独放宽；
    # 写方法(POST/PUT/PATCH/DELETE)默认沿用 RATE_LIMIT_GLOBAL 的严格限制，保证防护不缩小。
    RATE_LIMIT_READ: int = 300

    # 数据库
    # 默认 PostgreSQL（pgvector 扩展）；SQLite 仅作本地开发/单元测试。
    # 注意：若切换为 SQLite，database.py 会回退 create_all（DEBUG 模式），
    #       且 data_security.py / workers/db.py 会自动做驱动串转换，无需改代码。
    # ===== 国产化替换点（信创）=====
    # 达梦 DM8：安装 dmPython + sqlalchemy-dm 后切换驱动串，示例：
    #   DATABASE_URL=dm+dmPython://SYSDBA:<pwd>@<host>:5236/rag_knowlg
    # 人大金仓 KingbaseES V8（JDBC 风格 URL，兼容 PostgreSQL 协议）：
    #   DATABASE_URL=postgresql+psycopg2://system:<pwd>@<host>:54321/rag_knowlg
    # 麒麟 OS：代码无需改动，由容器镜像/运行环境承载（见 docs/xinchuang/）。
    DATABASE_URL: str = "postgresql+asyncpg://rag_user:rag_password@localhost:5432/rag_knowlg"
    # DB_PASSWORD 单独维护, 与 DATABASE_URL 中的密码须保持一致; 启动时由 secrets_check.py 校验
    DB_PASSWORD: str = ""
    # v12 C-2: 信创/国产库连接参数集中配置（消除硬编码的驱动/端口/路径）。
    # 达梦: DB_DRIVER=dm+dmPython · 金仓: DB_DRIVER=postgresql+psycopg2。
    # 当这些字段被显式设置时，用于合成 DATABASE_URL；否则回退上面的 DATABASE_URL。
    DB_DRIVER: str = "postgresql+asyncpg"
    DB_HOST: str = "localhost"
    DB_PORT: str = "5432"
    DB_NAME: str = "rag_knowlg"
    DB_USER: str = "rag_user"

    def build_database_url(self) -> str:
        """优先用分解字段合成 DATABASE_URL；只有组成字段全部显式非默认覆盖时才生效。
        返回合成 URL（供 database.py 拼接 asyncpg 时用）。"""
        explicit = {k: getattr(self, k) for k in ("DB_DRIVER", "DB_HOST", "DB_PORT", "DB_NAME", "DB_USER")}
        # 是否显式覆盖 Postgres 默认：至少一项与 pydantic 默认不同
        defaults = ("postgresql+asyncpg", "localhost", "5432", "rag_knowlg", "rag_user")
        if any(v != d for v, d in zip(explicit.values(), defaults)):
            return (
                f"{self.DB_DRIVER}://{self.DB_USER}:{self.DB_PASSWORD or self.DATABASE_URL.split('@')[0].split(':')[-1]}"
                f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
            )
        return self.DATABASE_URL

    # Redis
    REDIS_URL: str = "redis://localhost:6379/0"

    # Celery result 结果库（独立 db，broker 仍用 REDIS_URL db0）。
    # 缺省 db1，便于 Docker 环境变量覆盖，避免结果键与 broker 队列互相挤占内存。
    CELERY_RESULT_BACKEND: str = "redis://localhost:6379/1"

    # Milvus（向量库）
    MILVUS_HOST: str = "localhost"
    MILVUS_PORT: int = 19530

    # MinIO（对象存储）
    MINIO_ENDPOINT: str = "localhost:9000"
    MINIO_ACCESS_KEY: str = "minioadmin"
    MINIO_SECRET_KEY: str = "minioadmin"
    MINIO_BUCKET: str = "rag-knowlg"
    MINIO_SECURE: bool = False

    # Elasticsearch（关键词检索；别名 ES_URL）
    ELASTICSEARCH_URL: str = "http://localhost:9200"
    ES_USER: str = "elastic"
    ELASTIC_PASSWORD: str = ""

    # JWT
    JWT_SECRET_KEY: str = "change-me-in-production"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7

    # Task 15: MFA - 短期 MFA 令牌有效期 (分钟), 登录二步验证时下发
    MFA_TOKEN_EXPIRE_MINUTES: int = 5
    MFA_ISSUER_NAME: str = "RAG-Knowlg"

    # Task 16: SSO (SAML 2.0) 单点登录
    # 默认全部关闭, 配置 IdP 后启用
    SSO_ENABLED: bool = False
    SSO_IDP_SSO_URL: str | None = None      # IdP 单点登录 URL, SAML AuthnRequest 目标
    SSO_IDP_ENTITY_ID: str | None = None    # IdP 实体 ID
    SSO_SP_ENTITY_ID: str = "rag-knowlg-sp"    # SP 实体 ID
    SSO_SP_ACS_URL: str | None = None       # SP ACS 回调 URL, 例如 https://kb.example.com/api/v1/auth/sso/callback
    SSO_X509_CERT: str | None = None        # IdP 公钥证书 (PEM 内容), 用于校验 SAML Response 签名

    # Task 17: LDAP / AD 域认证
    # 默认全部关闭, 配置 LDAP 服务器后启用
    LDAP_ENABLED: bool = False
    LDAP_SERVER: str | None = None                       # 例如 "ldap://dc01.example.com:389"
    LDAP_BIND_DN: str | None = None                      # 管理员 bind DN (用于搜索用户, 可选)
    LDAP_BIND_PASSWORD: str = ""                            # 管理员密码 (从环境变量读, 不写入文件)
    LDAP_USER_SEARCH_BASE: str | None = None             # 例如 "ou=users,dc=example,dc=com"
    LDAP_USER_DN_TEMPLATE: str | None = None             # 例如 "uid={username},ou=users,dc=example,dc=com"
    LDAP_USE_SSL: bool = False
    LDAP_DEFAULT_ROLE: str = "viewer"                       # LDAP 首次登录自动创建用户的角色

    # LLM
    LLM_PROVIDER: str = "openai"
    LLM_API_KEY: str = ""
    LLM_MODEL: str = "gpt-4"
    LLM_BASE_URL: str | None = None
    # 本地/国产模型默认端点（LLM_BASE_URL 为空时的兜底地址，默认 Ollama OpenAI 兼容端点；
    # 切换 vLLM / 昇腾 MindIE 等 OpenAI 兼容服务时改此项即可）
    LLM_DEFAULT_BASE_URL: str = "http://localhost:11434/v1"
    # 任务类型路由（可配置）：{"main": {"model":..., "base_url":..., "api_key":..., "temperature":..., "max_tokens":...}, ...}
    # 空配置 → 全部任务回退全局默认（LLM_MODEL/LLM_BASE_URL/LLM_API_KEY），兼容现有部署
    LLM_ROUTING: dict = {}
    # 生成参数（控制回答一致性 + 流式超时）
    LLM_TEMPERATURE: float = 0.0          # 0=确定性输出，消除回答不一致
    LLM_SEED: int | None = 42          # 配合 temperature=0 固定采样
    LLM_MAX_TOKENS: int = 1024            # 单次回答最大 token 数
    LLM_REQUEST_TIMEOUT: int = 60         # LLM 整体请求超时（秒）
    LLM_STREAM_CHUNK_TIMEOUT: int = 30    # 流式单 chunk 超时（秒）

    # v12 B-2: 视觉理解（图纸/流程图）配置。复用 LLM_DEFAULT_BASE_URL 作为默认 OpenAI 兼容端点。
    LLM_VISION_MODEL: str = "qwen2.5-vl:3b"  # 视觉模型（ollama 或 OpenAI 兼容端点）
    RAG_ENABLE_VLM: bool = False            # 是否在文档解析后启用 VLM 视觉理解（False 时降级为纯 OCR/文本）
    RAG_VLM_TIMEOUT: int = 30               # 单次视觉理解超时（秒）
    RAG_VLM_FALLBACK: str = "ocr"           # VLM 不可用时的降级策略（ocr=纯OCR文本/文本层）
    SKILL_MULTI_DOC_CONCURRENCY: int = 3  # 多文档技能执行的并行度（受 GPU 显存限制，4GB GPU 建议≤3）

    # RAG 检索参数
    RAG_RETRIEVAL_TOP_K: int = 10         # 各路检索召回数（融合前）
    RAG_RERANK_TOP_K: int = 5             # Reranker 重排后保留数
    RAG_FINAL_TOP_K: int = 3              # 最终返回给前端的来源数
    RAG_CONTEXT_CHAR_LIMIT: int = 2000    # 送入 LLM prompt 的每条 chunk 最大字符数（chunk 实际 800 字符，原 300 截断过激进）
    RAG_ENABLE_RERANKER: bool = True      # 是否启用 BGE-Reranker
    RAG_MIN_RELEVANCE_SCORE: float = 0.65  # 最低相关度阈值，低于此值的检索结果过滤掉（避免 LLM 基于低相关度 context 幻觉；0.65 确保闲聊问题被过滤走兜底）
    # 重排模型原始分最低阈值（0.0 = 不启用，便于灰度）；作用于 rerank_score，在归一化之前过滤
    RAG_RERANK_MIN_SCORE: float = 0.0
    # 送入重排模型的候选上限（RRF 融合后可能多达 25 条，全量重排会显著增加 CPU 延迟）
    RAG_RERANK_CANDIDATE_LIMIT: int = 15
    RAG_QA_BOOST: float = 1.3  # QA chunk 在 RRF 融合中的 boost 系数（1.0=关闭，QA 切片因精度更高获得加权）
    # 行级表格子切片（表头+单行）在 RRF 融合中的 boost 系数：仅当 query 命中参数类属性词时生效（1.0=关闭）
    RAG_TABLE_ROW_BOOST: float = 1.2
    # LLM 上下文窗口（与 docker-compose.yml 的 OLLAMA_CONTEXT_LENGTH 保持一致）
    LLM_CONTEXT_WINDOW: int = 8192
    # 送入 LLM 的参考文档 token 预算（默认取窗口的 70%，留出余量）
    RAG_CONTEXT_TOKEN_BUDGET: int = 5734
    # 为「用户问题 + 回答指令 + 历史对话」预留的 token（不参与参考文档预算）
    RAG_RESERVED_TOKEN_FOR_QUERY: int = 1024
    # 知识图谱检索（Neo4j）
    RAG_ENABLE_GRAPH: bool = True         # 是否启用知识图谱检索（False 时降级两路检索）
    RAG_GRAPH_TOP_K: int = 5              # 知识图谱检索召回数
    RAG_ENABLE_MULTI_QUERY: bool = False  # [P2] 是否启用 Multi-query 检索（查询扩展+多路RRF融合，召回率+15-25%，但增加延迟）
    # [12.2] multi-query 门槛：仅"含设备型号（如 DMU 50/SK40）且长度<=该字符数"的短查询才走 multi-query；
    # <=0 表示不做长度限制（只要求含设备型号）。默认 32，保证开关关闭时默认行为完全不变。
    RAG_MULTI_QUERY_MAX_QUERY_CHARS: int = 32
    # [串答修复] 生成前属性冲突剔除：问题属性（device_spec/process_param）与切片来源属性明确冲突时，
    # 将该切片从注入 prompt 的 context 中剔除（仍保留在 sources 展示），避免 LLM 套用其他章节的数值。
    # 仅剔除"两侧属性均已明确识别且相互冲突"的切片；属性不确定则保留，绝不误伤正确切片。
    # 默认开启；灰度需回滚时置 False 即可完全恢复改动前行为。
    RAG_ATTR_CONFLICT_FILTER_ENABLED: bool = True

    # ===== M3: 绝密逻辑隔离（secret 级独立索引）=====
    # 开启后 classification=="secret" 的条目写入独立 secret collection/index，
    # 检索时仅具备 secret 直访资格的用户并行查询两套索引；关闭时行为完全回退单索引（默认）。
    SECRET_PHYSICAL_ISOLATION: bool = False
    MILVUS_COLLECTION_SECRET: str = "document_chunks_secret"
    ES_INDEX_SECRET: str = "knowledge_chunks_secret"

    # ===== M4: 防扩散 DLP =====
    # 机密/绝密预览是否叠加动态水印（用户名 + 时间 + 密级），关闭后前端不再叠加
    WATERMARK_ENABLED: bool = True
    # 绝密条目是否允许下载；False（默认）时 secret 下载一律拒绝（仅允许预览），
    # 即使 KB 策略 allow_secret_download 已开启也强制拦截
    SECRET_ALLOW_DOWNLOAD: bool = False

    # 意图识别
    INTENT_USE_LLM_FALLBACK: bool = True  # 规则未命中时是否调 LLM 兜底分类（GPU 推理 ~180ms）
    INTENT_CACHE_TTL: int = 600           # 意图识别 LLM 结果 Redis 缓存 TTL（秒，默认 10 分钟）
    INTENT_LLM_TIMEOUT: int = 5           # 意图识别 LLM 调用超时（秒）

    # QA 生成 LLM 兜底（规则提取不足时调用本地 Qwen2.5-1.5B 补充生成）
    QA_LLM_FALLBACK_ENABLED: bool = True       # 开关，关闭则走纯规则路径
    QA_LLM_FALLBACK_MIN_RULE_QA: int = 2       # 规则提取 <此值 且 chunk >200 字时触发 LLM 兜底
    QA_LLM_FALLBACK_MAX_PER_CHUNK: int = 3     # LLM 每个 chunk 最多生成 QA 对数

    # 查询改写
    QUERY_REWRITE_ENABLED: bool = True    # 是否启用查询改写（仅多轮触发）
    QUERY_REWRITE_CACHE_TTL: int = 300    # 改写结果 Redis 缓存 TTL（秒，默认 5 分钟）
    QUERY_REWRITE_LLM_TIMEOUT: int = 8    # 改写 LLM 调用超时（秒）
    QUERY_REWRITE_MAX_TOKENS: int = 64    # 改写输出最大 token 数

    # 知识图谱（Neo4j）
    NEO4J_URI: str = "bolt://neo4j:7687"
    NEO4J_USER: str = "neo4j"
    NEO4J_PASSWORD: str = "rag_knowlg_2026"
    # 国产化替换点：图数据库切换为兼容 bolt/cypher 的服务时，仅替换 NEO4J_URI 即可；
    # 仅关系型国产库（达梦/金仓）时可通过 RAG_ENABLE_GRAPH=false 降级两路检索。

    # 对话答案缓存（Redis）
    CHAT_ANSWER_CACHE_ENABLED: bool = True
    CHAT_ANSWER_CACHE_TTL: int = 3600  # 缓存 TTL（秒），默认 1 小时
    SEMANTIC_CACHE_ENABLED: bool = True
    SEMANTIC_CACHE_THRESHOLD: float = 0.95  # 余弦相似度阈值
    SEMANTIC_CACHE_EF_SEARCH: int = 40  # HNSW 索引查询 ef_search（召回/速度平衡，pgvector 默认推荐值）
    SEMANTIC_CACHE_MAX_ENTRIES: int = 10000  # 每租户+每个 fingerprint 最大缓存条数
    SEMANTIC_CACHE_GLOBAL_MAX_ENTRIES: int = 20000  # A6: 每租户全局最大缓存条数（跨 fingerprint）
    # A1: 负缓存（Negative Cache）防热点 miss 雪崩
    # RAG 召回为空或 LLM 异常时，将 query 标记为"近期 miss"，TTL 内相同 query 直接返回降级响应
    CHAT_NEGATIVE_CACHE_ENABLED: bool = True
    CHAT_NEGATIVE_CACHE_TTL: int = 30  # 负缓存 TTL（秒），短 TTL 避免脏数据
    # [P2] RAG 缓存版本号：检索逻辑变更时递增此值，自动失效所有旧缓存
    # 避免实体感知过滤等检索优化后，旧缓存的错误答案仍被命中
    RAG_CACHE_VERSION: str = "2"

    # Embedding
    EMBEDDING_MODEL: str = "BAAI/bge-m3"
    EMBEDDING_DEVICE: str = "cpu"

    # 安全
    ENCRYPTION_KEY: str = "change-me-32-bytes-key-here-!!"

    # 数据安全 (Task 18: DataSecurityManager)
    # base64 编码的 32 字节密钥; 生成方式:
    #   python -c "import os,base64;print(base64.b64encode(os.urandom(32)).decode())"
    # 未配置时启动打印警告, 加密降级为明文(带 PLAIN: 前缀), 不强制失败
    DATA_ENCRYPTION_KEY: str | None = None
    # 默认敏感字段, 用于 encrypt_dict / decrypt_dict
    SENSITIVE_DATA_FIELDS: list[str] = ["phone", "id_card", "email", "bank_card"]
    # 审计日志开关; 关闭后 audit_log 直接跳过
    AUDIT_LOG_ENABLED: bool = True
    # M7: RAG 检索埋点（action=retrieve）采样率，1.0=全量，0~1 按比例随机采样
    AUDIT_RETRIEVE_SAMPLE_RATE: float = 1.0

    # ===== M10: 端到端生态对接（AD/通讯录同步、OA 审批回调）=====
    # AD/通讯录成员同步开关；False 时 POST /api/v1/integrations/directory-sync 返回 403
    DIRECTORY_SYNC_ENABLED: bool = False
    # 通讯录同步令牌（X-Sync-Token 校验；为空视为未配置，端点返回 401）
    SYNC_TOKEN: str = ""
    # OA 审批回调令牌（X-OA-Token 校验；为空视为未配置，端点返回 401）
    OA_CALLBACK_TOKEN: str = ""
    # M5: 输出侧防护——会话 30min 内 secret 命中上限（超限后 secret 正文降级为审批提示）
    COMBINATION_ATTACK_LIMIT: int = 10
    # M5: 输出侧敏感重叠检测阈值（输出与 secret 片段 n-gram 重叠率 >= 此值即拦截）
    OUTPUT_LEAK_SIMILARITY: float = 0.6

    # 文件上传
    MAX_UPLOAD_SIZE: int = 50 * 1024 * 1024  # 50MB
    # md/json 与 txt/csv 一样按 UTF-8 纯文本解析（见 knowledge.parse_document_content），
    # 前端多个上传入口的 accept 也允许选择 .md/.json；此处补齐避免「选得中但传不上」被静默拒绝
    ALLOWED_EXTENSIONS: list = ["pdf", "docx", "doc", "xlsx", "xls", "pptx", "ppt", "txt", "csv", "md", "json", "png", "jpg", "jpeg"]

    # Ops Console（运维管控平台）
    # GitHub Actions API 集成（需 PAT with actions:read + actions:write scope）
    GITHUB_TOKEN: str = ""
    GITHUB_OWNER: str = ""
    GITHUB_REPO: str = ""
    # CD 部署目标
    DOCKER_REGISTRY: str = ""
    DEPLOY_SSH_HOST: str = ""
    DEPLOY_SSH_USER: str = "deploy"
    DEPLOY_SSH_KEY_PATH: str = "/app/keys/deploy_id_rsa"
    # 监控栈内部 URL（Prometheus / Alertmanager）
    # Alertmanager 启动参数 --web.route-prefix=/alertmanager，所有 API 路径需带该前缀
    PROMETHEUS_URL: str = "http://prometheus:9090"
    ALERTMANAGER_URL: str = "http://alertmanager:9093/alertmanager"

    # 审计日志增强（Phase 14-16）
    AUDIT_REALTIME_PUSH_ENABLED: bool = True       # 是否启用 Redis pubsub 实时推送
    AUDIT_ANOMALY_CHECK_INTERVAL_SEC: int = 300    # 异常检测轮询间隔（秒，默认 5 分钟）
    AUDIT_REPORT_OUTPUT_DIR: str = "/tmp/audit-reports"  # 报表归档目录
    # 制造业合规增强：WORM（只追加）归档存储，开启后禁止覆盖已存在的归档文件
    # 满足等保 2.0 三级防篡改存储要求
    AUDIT_ARCHIVE_WORM_ENABLED: bool = False

    # ===== Agent 数据源 + docx 报告生成 =====
    REPORT_DIR: str = "data/uploads/reports"              # 生成 docx 报告落盘目录
    DOCX_TEMPLATE_DIR: str = "data/uploads/docx_templates"  # docx 模板文件目录
    DATA_SOURCE_MAX_ROWS: int = 500                       # 单次数据源查询最大行数
    DATA_SOURCE_TIMEOUT: int = 15                         # 数据源查询超时（秒）
    DATA_SOURCE_ALLOWED_API_HOSTS: list = []              # HTTP API 数据源 SSRF 白名单（空=放行+告警日志）
    # P1-08: Text-to-SQL 生成超时（秒）；LLM 路由任务名 text2sql，未配置时回退全局默认模型
    TEXT2SQL_LLM_TIMEOUT: int = 10
    DOCX_CHART_ENABLED: bool = True                       # 是否启用报告图表生成
    DOCX_CHART_DPI: int = 150                             # 图表 PNG 分辨率

    # ===== 数据治理中台（P1-13）=====
    # 上传/建库入口是否走治理中台链路（run_pipeline → publish）。
    # true（默认）：新链路（版本/效期/密级/向量/图谱/审批联动 + 血缘）；
    # false：回退旧路径（parse_document_task → embed_chunks_task），旧实现保留可回滚。
    GOVERNANCE_ENABLE: bool = True
    # M1: 密级上限校验——条目密级提升超过 KB 上限时，是否自动升级 KB 密级上限。
    # true：自动把 kb.max_classification 升到新密级并落审计；false（默认）：直接拒绝写入。
    AUTO_ESCALATE_KB: bool = False
    # 低置信度 QA/图谱确认项在确认通过后是否自动触发 QA 向量化
    GOVERNANCE_CONFIRM_TRIGGER_QA_EMBED: bool = True
    # 质量分低于该阈值视为低质量，publish 时自动进入审批复核
    GOVERNANCE_LOW_QUALITY_THRESHOLD: float = 0.6
    # 治理工作台：高风险项（高密级/低置信/跨文档冲突）自动创建 ApprovalRequest 审批兜底
    GOVERNANCE_RISK_FALLBACK_ENABLED: bool = True
    # 加工流水线：步骤级自动重试次数与退避基数（秒，指数退避 base*2^(n-1)）
    PIPELINE_STEP_MAX_RETRIES: int = 2
    PIPELINE_STEP_RETRY_BACKOFF_SECONDS: int = 5
    # 加工流水线：LLM 增强（关系抽取/冲突结论标注）——默认关闭的可配置开关
    PIPELINE_LLM_RELATIONS_ENABLED: bool = False
    PIPELINE_LLM_CONFLICT_ANNOTATION_ENABLED: bool = False
    # 连接器定时同步扫描间隔（分钟，Celery beat 触发）
    CONNECTOR_SCHEDULE_CHECK_MINUTES: int = 1
    # P0-P3: 统一连接器能力抽象——凭证保险库主密钥（缺省回退 ENCRYPTION_KEY）
    CONNECTOR_VAULT_KEY: str | None = None
    # P3: 统一 Connector 管理入口开关（缺省关闭，不物理合并表）
    CONNECTOR_UNIFIED_ENTRY_ENABLE: bool = False

    # ===== M8: 权限申请扩展 + 维护责任人 =====
    # owner 组成员默认具备该条目编辑权（False 时仅 kb_editor/kb_admin 可编辑）
    OWNER_EDIT_BY_DEFAULT: bool = True
    # edit 访问审批默认授权时长（天），request-access 未传 duration_days 时使用
    EDIT_GRANT_DAYS: int = 30
    # 密级条目默认复核周期（天）：条目/库未单独配置 review_interval_days 时使用
    REVIEW_INTERVAL_DAYS: int = 90
    # 复核到期动作：warn=仅提示（needs_review 标记）/ freeze=冻结密级访问（检索/访问按无权限处理）
    REVIEW_OVERDUE_ACTION: str = "warn"
    # 责任人来源：knowledge_groups（本任务落地）/ department（预留，后续复用组织架构表）
    OWNER_SOURCE: str = "knowledge_groups"

    # ===== M9: 智能分级与脱敏披露 =====
    # 开启后上传/创建条目未显式指定密级时，由 classifier 输出建议密级
    # （高置信度自动采用；低置信度返回提示强制人工确认密级）
    AUTO_CLASSIFY_ENABLED: bool = False
    # 脱敏披露适用密级起点：密级 >= 该值的无权限片段改为脱敏披露（masked）而非直接丢弃；
    # 低于该值的密级（默认 confidential）仍维持「无权限直接丢弃」语义
    MASK_LEVEL: str = "secret"
    # 建议密级置信度阈值：confidence 低于该值标记 low_confidence，强制人工确认
    CLASSIFY_MIN_CONFIDENCE: float = 0.5

    class Config:
        env_file = ".env"
        case_sensitive = True


settings = Settings()
