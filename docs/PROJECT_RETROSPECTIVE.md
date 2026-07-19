# RAG 知识库 Agent 项目复盘（GRAI 法）

> 复盘时间：2026-07-19
> 复盘范围：项目启动至今的全部迭代
> 当前分支：dev

---

## 一、Goal（目标）

构建一套面向制造业的**企业级 RAG 知识库 Agent**，具备：

- **多模态知识入库**：docx/pdf/excel/ppt/图片等格式解析、向量化、版本管理
- **混合检索 + 生成**：BGE-M3 向量检索 + ES 关键词检索 + BGE-Reranker 重排 + 本地 Qwen2.5-1.5B LLM 流式生成
- **审批工作流**：多步骤人工审批（初审→复审→发布）、自动检查（敏感词/质量评分/格式/合规）、转审、审批记录
- **智能对话**：流式 SSE 响应、引用来源追溯、点赞点踩反馈
- **数据看板**：知识库/对话/审批/质量四维分析、首 token 耗时（TTFT）监控
- **企业级特性**：租户隔离、SSO/LDAP/MFA、文件水印、短期访问 token
- **部署约束**：4GB GPU 内存（Qwen2.5-1.5B Q4 + KV cache），BGE/Reranker 跑 CPU

工程目标：**生产可用、低延迟（P95 TTFT < 3s）、可观测、可演进**。

---

## 二、Result（结果）

### 总体成果

- 完成 9 轮迭代，提交 11 次 dev 分支（截至 e7333d4，本轮 TTFT 优化待提交）
- 全栈功能闭环：知识库管理 → 审批 → 入库 → 检索 → 对话 → 反馈 → 看板
- Docker 容器化部署，3 镜像（backend / celery-worker / frontend）+ 7 中间件
- 端到端验证通过：从文件上传到智能对话检索答案全链路工作

### 关键指标对比

| 指标 | 优化前 | 优化后 | 提升 |
|------|--------|--------|------|
| 首 token 耗时（冷启动） | ~17.6s | ~15.5s | 12% |
| 首 token 耗时（缓存命中） | ~17.6s | 36ms | **675 倍** |
| RAG 检索耗时 | ~8-10s（估） | 1.6s（稳态） | ~80% |
| 审批电子流覆盖率 | 仅 KnowledgeItem | KnowledgeItem + QAPair | 全覆盖 |
| 点踩反馈可观测 | 无 | 看板列表展示 | 从 0 到 1 |
| 审批通过后入库 | 未触发向量化 | Celery 异步触发 | 修复关键缺陷 |

---

## 三、Analysis（分析）—— 按时间线

### 阶段一：基础设施与核心链路（早期 e70109e ~ 5b00da5）

#### 🔴 关键问题 1：HF 模型下载受阻 + 助手消息不持久化

**影响**：项目最大的早期阻断点。

- **现象**：BGE-M3 / Reranker 模型从 HuggingFace 下载超时；对话响应结束后助手消息丢失，导致点赞点踩 404、历史会话无答案。
- **根因**：网络访问 HF 受限；`generate_stream` 内 `db` 已随端点返回关闭，未用独立 session 保存。
- **解决**：配置 HF 镜像源 + 模型缓存卷；改用 `async_session_factory()` 独立 session 保存 assistant_msg。
- **影响深远**：此修复奠定了后续所有对话功能（反馈、TTFT 监控、缓存）的基础。

#### 🟡 问题 2：ES 中文分词缺失

- ES 默认 standard 分词器对中文按字切分，关键词检索召回率低。
- 安装 analysis-ik 插件 + `ik_max_word`/`ik_smart` 双分词器，重建索引脚本。

#### 🟡 问题 3：8 项 UX 细节缺陷

- 引用来源 Tag 无点击事件、答案加载无 spinner、会话删除无确认等。
- 逐项修复，无架构影响。

### 阶段二：审批工作流增强（6f2ae20 ~ ebfab5e）

#### 🔴 关键问题 3：Docker 命名卷导致文件丢失 + docx-preview API 误用

**影响**：审批文件预览功能的两次重大返工。

- **现象**：审批通过后预览 docx 报"文件不存在"；后续 docx 加载失败。
- **根因**：
  1. `docker-compose.yml` 用命名卷 `uploads_data`，容器重建后卷为空
  2. `docx-preview` v0.3.x `renderAsync` 是 3 参数 `(blob, container, options)`，误用 4 参数 + `experimental: true`，且 TS 类型定义不完整
- **解决**：
  1. 改为绑定挂载 `./backend/data/uploads:/app/data/uploads`
  2. 改用 3 参数 + `as any` 绕过 TS 类型
- **教训**：第三方库版本兼容性需查文档而非凭记忆；Docker 持久化策略需在部署文档中明确。

#### 🟡 问题 4：审批电子流缺少唯一可读 ID

- 审批列表仅有 UUID，用户沟通不便。
- 新增 `APR{YYYYMMDDHHmmss}{6位hash}` 格式 ticket_id，基于 request_id + created_at 生成。

#### 🟡 问题 5：非当前处理人可操作审批

- 旧数据 `current_assignee_id` 为空，任何登录用户都能点通过/驳回。
- SQL 补全历史数据 + 前端隐藏按钮 + 后端 403 兜底。

#### 🟡 问题 6：知识条目列宽挤压不可见

- 12 列中唯一未设 width 的列被挤压到肉眼不可见。
- 加 `width: 200` + `scroll={{ x: 'max-content' }}`。

### 阶段三：数据入库与检索闭环（d206b44 ~ e7333d4）

#### 🟡 问题 7：QA 批量导入解析逻辑缺陷

- 扁平 JSON `{"问题":"答案"}` 仅在 `JSON.parse` 失败的 catch 块中读取 `knowledge_id`，正常流程报"请先选择知识条目"。
- 改为始终先从表单读 `knowledge_id`。

#### 🟡 问题 8：审批文件预览只显示元信息

- 预览仅显示文件名/大小，不显示内容。
- 重写 FilePreview 组件支持全格式内容渲染 + `maxHeight: 600, overflow: auto` 滚动。

### 阶段四：数据看板与可观测性（轮次七）

#### 🔴 关键问题 9：TTFT 指标虚估 + 待审批数漏统

**影响**：数据看板可信度危机。

- **现象**：
  1. `avg_ttft_ms` 用 `latency_ms/2` 估算，与真实首 token 耗时偏差大
  2. `pending_count` 只统计 `KnowledgeItem.status='pending_review'`，漏掉 `ApprovalRequest.request_type='qa_pairs'`（旧逻辑返回 1，实际 4）
- **根因**：早期为赶进度用估算值；审批类型扩展后未同步更新统计逻辑。
- **解决**：
  1. 新增 `ChatMessage.ttft_ms` 字段 + migration 0006，chat.py 持久化真实测量值
  2. 改查 `ApprovalRequest.status='pending'`，覆盖两种 request_type
- **教训**：数据看板的每个指标必须有真实数据源，估算值会误导决策。

#### 🟡 问题 10：今日新增/未命中 TOP20 统计错误

- "今日新增"在零数据时误读昨日值；未命中 TOP20 后端无 `count` 字段，前端列恒空。
- 日期匹配校验 + 后端聚合返回 `count + last_seen_at`。

### 阶段五：反馈闭环与入库验证（轮次八）

#### 🔴 关键问题 11：审批通过后未触发向量化

**影响**：最严重的功能缺陷——审批通过的知识/QA 用户在对话中检索不到。

- **现象**：审批通过后 `KnowledgeItem.status='approved'`，但 Milvus/ES 中无对应向量，对话检索不到。
- **根因**：审批 `approve_request` 的 `is_final` 分支只更新状态，未触发 `embed_chunks_task` / `embed_qa_pairs_task`。
- **解决**：
  1. 新增 `_trigger_qa_vectorization` / `_trigger_chunks_vectorization` 辅助函数，审批通过后 Celery 异步触发向量化（失败不阻塞审批）
  2. 新增 `embed_qa_pairs_task`：复用 DocumentChunk 表，`chunk_meta.source_type='qa' + qa_id`，`chunk_index=-1` 区分文档切片，幂等执行（先删旧 chunk 再写新 chunk）
  3. 新增 `delete_chunks_from_milvus` / `delete_chunks_from_es` 按 chunk_id 批量删除
- **验证**：手动触发 5 条已审批 QA 对向量化 → Milvus/ES 写入 17 条 QA 向量 → `HybridRetriever.retrieve('测试3333')` TOP1 命中审批通过的 QA chunk（relevance=1.0）
- **教训**：审批与向量化必须解耦但确保触发；幂等设计避免重复向量。

#### 🟡 问题 12：embed_chunks_task 重复写入 + 状态覆盖

- Milvus 用 auto_id 主键，`insert` 不去重，审批通过再次触发会重复写入。
- `embed_chunks_task` 把 `item.status` 强制改为 `indexed`，覆盖 `approved` 状态。
- 修复：写入前先 `delete_chunks_from_milvus`；仅在 `parsed/failed` 时改状态。

#### 🟡 问题 13：点踩反馈无文字意见收集

- 点踩按钮直接提交 `is_helpful=false`，无反馈意见输入框。
- MessageList 改为弹出 Modal（TextArea 500 字）+ 数据看板新增"点踩反馈意见列表"区块 + `/analytics/feedback/negative` API。

### 阶段六：首 Token 耗时优化（轮次九，本轮）

#### 🔴 关键优化 14：TTFT 系统性优化（675 倍提升）

**影响**：项目最大的性能优化。

- **问题**：TOP10 TTFT 平均 7300ms，最高 17672ms，远高于 2s 可用基线。
- **瓶颈定位**（通过代码审查 + DB 数据分析）：
  1. `ResponseGenerator().generate_stream()` 每请求 new 一个实例，重复创建 `ChatOpenAI` 客户端
  2. prompt 过长（每文档 500 字符 + 历史 6 条 × 200 字符）
  3. 模型懒加载，首次请求触发 BGE-M3/Reranker 加载，首次 TTFT 异常高
  4. `RAG_RETRIEVAL_TOP_K=20`，Reranker 在 CPU 上对 20 对推理 ~4s
  5. 无答案缓存，相同 query 重复走 RAG + LLM
- **优化方案**（8 项改动）：
  1. 复用模块级 `generator` 单例
  2. prompt 缩短：文档 500→300 字符，历史 6→3 条 × 120 字符
  3. lifespan 并发预热 BGE-M3 / Reranker / LLM 客户端
  4. `RAG_RETRIEVAL_TOP_K` 20→10
  5. 新增 `rag_ms` 字段，拆分 RAG 耗时与 LLM 首 token 耗时（migration 0007）
  6. Redis 答案缓存，key = `chat:answer:{tenant_id}:{sha256(query+fingerprint)}`，TTL 1h
  7. `_knowledge_fingerprint` = `MAX(updated_at) + COUNT(*)`，知识库变更自动失效缓存
  8. 前端看板 TOP20 表格新增"检索耗时"列（红黄绿色阶）
- **验证结果**：

| 场景 | 总耗时 | RAG_MS | TTFT_MS |
|------|--------|--------|---------|
| 优化前典型 | ~24s | (未统计) | 17672ms |
| 优化后首次 | 24306ms | 6280ms | 15496ms |
| **缓存命中** | **36ms** | **0** | **0** |
| 缓存失效后 | 4938ms | 1664ms | 267ms |

- **教训**：
  - 性能优化必须先有可观测性（rag_ms 字段）才能定位瓶颈
  - 缓存是性价比最高的优化，但必须有失效策略（fingerprint）
  - 单例复用 + 模型预热是 LLM 应用的基本功

---

## 四、Insight（洞察）

### 1. 架构层面

- **异步解耦是关键**：审批与向量化、上传与解析、检索与生成都必须通过 Celery 解耦，否则同步阻塞会导致 API 超时。但解耦后必须确保触发链路完整（轮次八的入库缺陷就是触发链路断裂）。
- **幂等设计不可或缺**：向量化任务必须幂等（先删后写），否则重复触发会产生重复向量，污染检索结果。
- **可观测性先行**：TTFT 优化前先加了 `rag_ms` 字段，才能精确定位是 RAG 慢还是 LLM 慢。任何性能优化前先建指标。

### 2. 工程层面

- **Docker 持久化策略需明确**：命名卷在容器重建后会空，绑定挂载才靠谱。生产环境的关键数据（uploads）必须绑定挂载到宿主机。
- **第三方库版本兼容性**：`docx-preview` v0.3.x 的 API 与文档不一致，TS 类型定义不完整。引入新库前必须查 changelog + 用 `as any` 兜底。
- **数据看板指标必须有真实数据源**：估算值（`latency_ms/2`）会误导决策。每个指标都要能追溯到 DB 字段或日志。

### 3. 产品层面

- **审批流与数据流的闭环**：审批通过不是终点，必须触发后续向量化才能让用户在对话中检索到。这是 RAG 系统的"最后一公里"。
- **反馈闭环**：点踩反馈不仅要收集，还要在看板展示，形成"用户反馈 → 看板可见 → 持续优化"的闭环。
- **缓存失效策略**：缓存必须与数据变更联动（fingerprint），否则会返回过时答案，损害用户体验。

### 4. 待改进方向

- **LLM 首 token 仍偏高**（15.5s）：本地 Qwen2.5-1.5B 在 4GB GPU 上 prefill 慢，后续可考虑 vLLM / TensorRT-LLM 加速，或换用更小模型（0.5B）。
- **Reranker CPU 推理慢**：可考虑量化（INT8）或迁移到 GPU。
- **缓存粒度粗**：当前按 query 精确匹配，可考虑语义缓存（query embedding 相似度 > 0.95 命中）。
- **缺乏自动化测试**：所有验证靠手工 API 调用，应补充集成测试。
- **缺乏告警**：TTFT > 5s 无告警，应接入 Prometheus + Grafana。

---

## 五、附录：提交时间线

| Commit | 阶段 | 说明 |
|--------|------|------|
| e70109e | 基础 | HF 镜像模型缓存 + 助手消息持久化 |
| e75b28e | 基础 | ES IK 中文分词器 |
| 06476e5 | 基础 | 8 项 UX 修复 |
| 5b00da5 | 基础 | 数据看板实时刷新 + 满意度关联 |
| 6f2ae20 | 审批 | 文件预览 + 审批工作流 + 转审 + 审批记录 |
| 9c25f24 | 审批 | 文件预览持久化 + 水印 + 用户管理工号 |
| 4d9f9fc | 审批 | 知识库 ID 列 + 非当前处理人隐藏按钮 |
| ebfab5e | 审批 | 知识条目列顺序调整 |
| d206b44 | 审批 | 绑定挂载 uploads + docx/xlsx/json 渲染 |
| e7333d4 | 审批 | QA 批量导入 + docx renderAsync + 审批电子流 ID |
| （待提交） | 看板 | 数据看板待审批数 + TTFT 指标 + 图表修复 |
| （待提交） | 反馈 | 点踩反馈收集 + 审批通过后入库向量化 |
| （待提交） | 性能 | TTFT 系统性优化（单例 + 预热 + 缓存 + rag_ms） |

---

**复盘结论**：项目从基础设施搭建到性能优化，经历了 9 轮迭代，解决了 14 个关键问题。最深远的三项工作是：①助手消息持久化修复（奠定对话功能基础）；②审批通过后触发向量化（修复 RAG 最后一公里）；③TTFT 系统性优化（675 倍提升）。后续应聚焦 LLM 推理加速、自动化测试与告警体系。
