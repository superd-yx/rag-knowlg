# 运维管控（ops）高保真设计稿整改方案

> 生成时间：2026-08-25 21:29:01（本地时间）
> 设计稿：`design-redesign/ops.html`（左侧 3 组 10 区导航：监控/诊断/管理）
> 当前实现：`frontend/src/app/ops/*`（monitoring / alerts / incident / logs / trace / tests / pipeline / config / audit / backup / monitor-panel，共 11 个路由）
> 后端接口：`backend/app/api/v1/ops.py`
> 目标：运维管控 10 个区的内容/布局/交互与设计稿**一比一复刻**。
> 约定符号：✅已对齐 ｜ ⚠️部分对齐需增强 ｜ ❌缺失/未实现 ｜ 🔵后端需配合 ｜ 📌无数据/占位

---

## 〇、整改总览

| 分区 | 现状（Before） | 设计目标（After） | 优先级 |
|------|---------------|------------------|--------|
| 运维监控 | 6 张 KPI 卡（服务健康/活跃告警/TTFT/Cache/Celery/DB）+ 拓扑图 + 服务实例表 + Grafana 下拉 | 4 张实时指标卡（QPS/响应/错误率/会话，带状态点+Sparkline）+ 服务状态列表 + 资源使用率进度条 | P0 |
| 告警中心 | 6 张 Statistic + 表格 + 确认/消除 + 测试告警 | 统计（严重/重要/信息/今日新增）+ 告警列表（级别 tag + 状态 pill + 处理/详情） | P0 |
| 事件管理 | Statistic + antd 表格 + 详情抽屉 | 事件卡片列表（INC 编号 + 标题 + P 级 tag + pill 状态 + 影响范围/处理人 meta） | P1 |
| 日志搜索 | 容器/级别/关键词表格搜索 | 级别/时间/关键词筛选条 + 终端风格日志流（log-terminal 彩色行） | P1 |
| 对话链路追踪 | 追踪汇总表格 + 节点详情/AI 诊断 Modal | 链路流程节点图（trace-flow 箭头+耗时+状态）+ 耗时分解表格 | P0 |
| 自动化测试 | 用例 CRUD 表格 + 运行记录 Tab | 统计 + 工具栏（执行/导入/导出/配置脚本/版本基线）+ 双栏（套件树 + 用例列表）+ 版本基线批量执行卡 | P1 |
| CI/CD 流水线 | Statistic + 运行表格 + 部署历史 | 统计 + 流水线卡片列表（步骤时间轴 done/current/failed/pending + 触发方式/重新执行） | P0 |
| 配置中心 | 表单式 Tabs（监控/流水线/测试/Prompt/对话） | 首页热门问题配置（手动/自动模式）+ Prompt 模板编辑器 + 配置列表表格 | P1 |
| 审计日志 | 6 子 Tab ✅；日志查询为统计卡+趋势图+表格+抽屉 | 6 子 Tab；日志查询表格 + 展开行 修改前/修改后 JSON Diff | P1 |
| 备份管理 | 配置 + 手动备份 + 恢复 + 表格（无统计卡/下载） | 统计（总数/成功/失败/总大小）+ 备份列表（恢复/下载） | P2 |

> 额外说明：当前实现另有 `monitor-panel`（自定义面板，11 个导航项），设计稿**无此页签**——作为扩展功能保留，不在本次整改范围内；`/ops/test-cases` 为独立用例路由，可保留或并入自动化测试。

---

## 一、运维监控

当前实现：[monitoring/page.tsx](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/ops/monitoring/page.tsx)

| 对照项 | 现状（Before） | 设计目标（After） | 整改动作 |
|--------|---------------|------------------|---------|
| 实时指标卡 | 6 张：服务健康/活跃告警/TTFT P95/缓存命中率/Celery 积压/DB 连接数（无状态点、无 Sparkline） | 4 张：QPS/平均响应时间/错误率/活跃会话，含状态点（正常/上升）+ 数值单位 + Sparkline 面积线 | 新增 metric-card 组件（复用 .metric-card 样式 + Sparkline），重映射指标 🔵 后端补 QPS/错误率/会话等聚合字段 |
| 服务状态列表 | ❌ 无（有服务实例表：容器状态/健康/日志下载） | service-list：8 个服务，列=名称/状态/可用性/平均响应/实例，行尾 诊断/详情按钮 | 新增服务状态列表卡片，替换/补充实例表 🔵 后端补可用性/平均响应聚合 |
| 资源使用率 | ❌ 无（诊断 Modal 内有"资源使用"小卡） | 资源使用率卡片：CPU/内存/磁盘/网络 4 项，图标+名称+百分比+进度条+用量明细+趋势 | 新增 resource-item 进度条组件 🔵 后端补集群资源指标 |
| 服务拓扑图 | ✅ 自定义拓扑（分层分组+连线+节点详情） | 设计稿未单独画拓扑，可保留 | ✅ 保留 |
| Grafana 仪表盘 | 下拉切换 iframe | 顶部 Grafana 卡片（请求量/延迟/错误率实时监控） | 调整为卡片化入口 🔵 复用 getGrafanaDashboards |
| AI 诊断 | ✅ 一键诊断 + 报告 Modal | 服务状态列表"诊断"按钮 + 诊断弹窗（版本/实例/健康检查/错误日志/重启） | 对齐诊断弹窗内容（补健康检查项/最近错误日志/重启服务） |

---

## 二、告警中心

当前实现：[alerts/page.tsx](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/ops/alerts/page.tsx)

| 对照项 | 现状（Before） | 设计目标（After） | 整改动作 |
|--------|---------------|------------------|---------|
| 统计概览 | 6 张 Statistic（活跃告警/Prometheus/审计异常/健康/异常/故障容器） | 4 个统计块：严重(红点)/重要(黄点)/信息(蓝点)/今日新增 | 对齐为 stat-card-block 4 块（含 status-dot）🔵 后端补按级别计数+今日新增 |
| 工具栏 | 筛选 + 测试告警 | 右侧「测试告警」主按钮 + 表格 | 微调 |
| 告警列表 | 表格（级别 tag/标题/来源/时间/状态/操作：确认/消除） | 表格：级别 tag（严重/重要/信息）+ 状态 pill（未处理/处理中/已解决）+ 操作（处理/详情） | 级别改 tag 语义色、状态改 pill，操作改"处理/详情" |
| 告警历史 | Modal 时间线 ✅ | 设计稿未画，可保留 | ✅ |
| 分页 | antd 默认 | 共 X 条 + 页码 + 页大小 + 跳页 | 对齐页脚样式 |

---

## 三、事件管理

当前实现：[incident/page.tsx](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/ops/incident/page.tsx)

| 对照项 | 现状（Before） | 设计目标（After） | 整改动作 |
|--------|---------------|------------------|---------|
| 列表形态 | antd 表格（ID/标题/级别/状态/影响范围/处理人/时间/操作） | incident-card 卡片列表：INC-编号 + 标题 + P1/P2/P3 tag + pill 状态；meta 行（影响范围/处理人/创建/更新）；描述 | 重构为事件卡片列表 ✅ 数据字段基本齐全 |
| 统计 | 4 张 Statistic（总数/处理中/待处理/已解决） | 卡片头部 tag「4 个事件 · 2 个处理中」 | 改为头部统计 tag |
| 筛选 | 状态/级别 Select | 设计稿为纯列表 + 分页（可保留筛选） | 保留筛选，微调 |
| 详情 | Drawer + Timeline ✅ | 事件卡片可含处理记录 | ✅ 保留 |
| 分页 | antd 默认 | 共 X 条 + 页大小 + 跳页 | 对齐页脚 |

---

## 四、日志搜索

当前实现：[logs/page.tsx](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/ops/logs/page.tsx)

| 对照项 | 现状（Before） | 设计目标（After） | 整改动作 |
|--------|---------------|------------------|---------|
| 筛选条 | 关键词 + 容器 + 级别 + 搜索 | 级别 Select + 时间范围 Select + 搜索框(含图标) + 搜索按钮 | 对齐筛选条结构 |
| 日志展示 | antd 表格（容器/级别/消息/时间） | log-terminal 终端流：每行 = 时间(等宽) + [级别]彩色 + 服务列 + 消息 | 重构为 log-terminal 样式（终端背景 + 彩色级别 + 服务列对齐） |
| 匹配数 | 无 | 头部 tag「10 条匹配」 | 补匹配数 tag |
| 分页 | antd 默认 | 共 X 条 + 页大小 + 跳页 | 对齐页脚 |

---

## 五、对话链路追踪

当前实现：[trace/page.tsx](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/ops/trace/page.tsx)

| 对照项 | 现状（Before） | 设计目标（After） | 整改动作 |
|--------|---------------|------------------|---------|
| 链路流程 | ❌ 无流程图（追踪汇总表格：意图/节点数/失败数/总耗时/状态分布） | trace-flow 节点流程图：节点(序号图标+名称+耗时) + 箭头连接，状态 ok/failed/slow/skipped；失败/慢节点带「🤖 AI 诊断」按钮 | 新增链路流程节点图组件（按 trace 节点数组渲染）✅ 数据源 getChatTraces 节点详情 |
| 耗时分解 | 节点详情 Modal | 耗时分解表格：步骤名/开始时间/结束时间/耗时/状态（正常/失败/跳过） | 新增表格（复用节点数据） |
| 工具栏 | 会话筛选 + 查询 | 会话 ID 搜索 + 时间范围 + 查询链路 + 右侧「总耗时」tag | 对齐工具栏 |
| AI 诊断 | ✅ 节点 AI 诊断 Modal | 流程图上失败/慢节点直接触发 | 复用现有诊断 Modal |

---

## 六、自动化测试

当前实现：[tests/page.tsx](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/ops/tests/page.tsx) + [TestCaseTab.tsx](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/ops/tests/TestCaseTab.tsx) + [TestRunsTab.tsx](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/ops/tests/TestRunsTab.tsx)

| 对照项 | 现状（Before） | 设计目标（After） | 整改动作 |
|--------|---------------|------------------|---------|
| 统计 | TestCaseTab 有统计、TestRunsTab 有执行统计 | 顶部 stat-row：测试套件/通过/失败/跳过 | 统一为顶部 stat-row 4 块 |
| 工具栏 | 用例表格自带操作 | 执行测试/导入用例/导出用例/配置脚本 + 版本基线 Select + 搜索 | 补「配置脚本」入口与版本基线 |
| 套件树 | ❌ 无（仅用例平铺列表） | 左列 test-tree-card：套件文件夹树（folder/leaf + 数量）+ 新建套件 + 版本基线 | 新增套件树组件 🔵 后端需补套件/分组接口（或前端按 module 字段聚合） |
| 用例列表 | ✅ 表格（ID/名称/类型/优先级/上次结果/耗时/操作） | 右侧用例表格 + 复选框全选 + 手动/自动 mode-switch + 执行选中 | 补复选框列、mode-switch |
| 版本基线批量执行 | ❌ 无 | baseline-card：当前基线/关联用例(156 个)/上次执行(成功率 94.2%)/执行模式(每日 02:00) + 批量执行/查看历史 | 新增版本基线批量执行卡 🔵 后端补基线批量执行接口 |
| 运行记录 | TestRunsTab ✅（统计+趋势+历史+报告抽屉） | 设计稿未单列运行记录页 | ✅ 保留为附加 Tab |

---

## 七、CI/CD 流水线

当前实现：[pipeline/page.tsx](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/ops/pipeline/page.tsx)

| 对照项 | 现状（Before） | 设计目标（After） | 整改动作 |
|--------|---------------|------------------|---------|
| 统计 | 4 张 Statistic（最新构建/今日构建/成功率/部署数） | stat-row：流水线总数/今日执行/成功/失败 | 对齐 stat-card-block |
| 流水线列表 | antd 表格（名称/分支/状态/触发/耗时/时间/操作） | pipeline-card-v2 卡片：状态点 + 名称 + 分支 + **步骤时间轴**（done/current/failed/pending，每步名称+耗时）+ 触发方式 tag + 总耗时 + 重新执行 | 重构为卡片 + 步骤时间轴 🔵 后端需补 steps 明细（或前端按 run 结构渲染） |
| 工具栏 | 触发部署 + 筛选 | 新建流水线/执行历史 + 分支/状态筛选 + 搜索 | 补按钮与筛选 |
| 部署历史 | ✅ 表格 + 部署 Modal | 设计稿未单列，可保留 | ✅ |
| 分页 | antd 默认 | 共 X 条 + 页大小 + 跳页 | 对齐页脚 |

---

## 八、配置中心

当前实现：[config/page.tsx](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/ops/config/page.tsx)

| 对照项 | 现状（Before） | 设计目标（After） | 整改动作 |
|--------|---------------|------------------|---------|
| 页面结构 | 5 个 Tabs（监控/流水线/测试/Prompt/对话配置）——表单式 | 纵向区块：首页热门问题配置 + Prompt 模板编辑器 + 配置列表 | 重构为区块式布局（保留原配置表单作为"高级设置"入口） |
| 首页热门问题配置 | ❌ 无 | 手动/自动模式 switch；手动=热门问题行(拖拽+输入+知识库 Select+启用 toggle+删除)；自动=数据源/更新频率/最大数量/排除关键词 tag + 立即刷新 + 热门问题预览(热度分+来源 tag) | 新增热门问题配置区块 🔵 后端新增热门问题配置/刷新/预览接口 |
| Prompt 模板编辑器 | PromptConfigForm ✅（左模板列表+右编辑器+变量+重置+预览+保存） | prompt-editor：左模板列表 + 右侧名称输入/重置默认/变量 chips/textarea/预览/保存 | 已对齐，微调样式 |
| 配置列表 | ❌ 无（配置散落在各表单） | 配置列表表格：配置项/当前值/环境(生产/测试 tag)/修改人/修改时间/操作(编辑) | 新增配置列表表格 🔵 后端补配置项历史/环境字段 |
| 对话配置 | ✅ ChatConfigTab（会话超时/流式等） | 设计稿并入配置列表/热门问题，未单列 | 保留为附加 Tabs |

---

## 九、审计日志

当前实现：[audit/page.tsx](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/ops/audit/page.tsx) + 6 子 Tab（LogQueryTab / RealtimeTab / AnomalyTab / ReplayTab / ReportsTab / RetentionTab）

| 对照项 | 现状（Before） | 设计目标（After） | 整改动作 |
|--------|---------------|------------------|---------|
| 子页签结构 | ✅ 6 子 Tab：日志查询/实时监控/异常检测/操作回放/合规报表/保留策略 | 同左（query/realtime/anomaly/replay/report/retention） | ✅ 对齐 |
| 日志查询 | 统计卡 + 操作趋势(近30天) + TOP10 活跃用户 + 表格 + 详情 Drawer | 审计记录表格 + 展开行显示 修改前/修改后 JSON Diff（audit-diff 双列 pre） | 补表格展开行 diff 视图 ✅ 数据含 before/after |
| 实时监控 | RealtimeTab（待核实现状） | 实时审计流 + 统计 | 按设计稿对齐样式 |
| 异常检测 | AnomalyTab（待核实现状） | 异常规则/触发列表 | 按设计稿对齐样式 |
| 操作回放 | ReplayTab（待核实现状） | 回放步骤时间线 | 按设计稿对齐样式 |
| 合规报表 | ReportsTab（待核实现状） | 报表卡列表 + 导出 | 按设计稿对齐样式 |
| 保留策略 | RetentionTab（待核实现状） | 保留天数配置 | 按设计稿对齐样式 |

---

## 十、备份管理

当前实现：[backup/page.tsx](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/ops/backup/page.tsx)

| 对照项 | 现状（Before） | 设计目标（After） | 整改动作 |
|--------|---------------|------------------|---------|
| 统计 | ❌ 无统计卡 | stat-row：备份总数/成功/失败/总大小(GB) | 新增 stat-card-block 🔵 后端补聚合统计 |
| 备份列表 | ✅ 表格（ID/类型/范围/大小/状态/创建时间/操作） | 表格：备份 ID/类型(全量 tag-primary/增量 tag-default)/范围/大小/状态/创建时间/操作(恢复/下载) | 对齐类型 tag；补「下载」操作 🔵 后端补下载接口 |
| 手动备份 | ✅ Modal（范围/类型/MinIO） | 设计稿未单列，可保留 | ✅ |
| 定时配置 | ✅ 配置面板（频率/时间/范围/保留） | 设计稿未单列，可保留 | ✅ |
| 恢复 | ✅ 恢复 Modal（目标/重建） | 表格行「恢复」入口 | ✅ 保留 |

---

## 十一、后端未实现 / 需新增能力（🔵）

| # | 能力 | 现状 | 整改 |
|---|---|---|---|
| 1 | 实时指标聚合（QPS/平均响应/错误率/活跃会话 + 趋势序列） | `getMonitoringOverview` 返回服务健康/活跃告警等 | 新增/扩展 overview 字段 + sparkline 序列 |
| 2 | 服务状态列表聚合（可用性/平均响应/实例数） | `getServices` 为容器实例明细 | 新增服务级聚合接口（8 类服务） |
| 3 | 集群资源使用率（CPU/内存/磁盘/网络 + 用量 + 趋势） | 无 | 新增资源指标接口（含趋势 delta） |
| 4 | 告警按级别统计（严重/重要/信息 + 今日新增） | `getAlertCenter` 有计数 | 扩展统计字段 |
| 5 | 测试套件树/分组 + 版本基线批量执行 | 用例 CRUD/批量执行已存在 | 新增套件分组接口（或前端按 module 聚合）+ 基线批量执行 |
| 6 | 流水线步骤明细（steps：name/duration/status） | `getPipelineRuns` 返回运行汇总 | 扩展 steps 字段，前端渲染时间轴 |
| 7 | 首页热门问题配置（手动列表/自动数据源/更新频率/最大数量/排除关键词 + 刷新/预览） | 无 | 新增热门问题配置表 + CRUD + 预览/刷新接口 |
| 8 | 配置列表（配置项/环境/修改人/修改时间/历史） | 各配置接口分散 | 新增统一配置列表/历史接口 |
| 9 | 备份聚合统计（总数/成功/失败/总大小）+ 下载 | `getBackups` 返回分页 | 扩展 stats + 新增 download 接口 |
| 10 | 审计展开行 Diff 数据 | `getAuditLogs`/`getAuditLog` 返回记录 | 确认 before/after 字段齐全即可 |
| 11 | 服务诊断弹窗补充（健康检查项/最近错误日志/重启） | `generateDiagnoseReport` 已存在 | 扩展诊断返回结构 |

---

## 十二、无数据 / 占位清单（📌）

| 分区 | 项目 | 状态 |
|---|---|---|
| 运维监控 | 实时指标（QPS/错误率/活跃会话）与 Sparkline | 🔵 后端无聚合字段，前端无数据 |
| 运维监控 | 服务状态列表（可用性/平均响应/实例） | 🔵 需服务级聚合 |
| 运维监控 | 资源使用率（CPU/内存/磁盘/网络） | 🔵 需集群资源接口 |
| 告警中心 | 严重/重要/信息/今日新增统计 | 🔵 需按级别计数 |
| 自动化测试 | 套件树、版本基线批量执行 | 🔵 需套件/基线接口 |
| 流水线 | 步骤时间轴明细 | 🔵 需 steps 字段 |
| 配置中心 | 热门问题配置、配置列表 | 🔵 需新增接口与数据 |
| 备份管理 | 统计卡、下载操作 | 🔵 需 stats/download 接口 |
| 审计日志 | 展开行 JSON Diff | ⚠️ 数据具备，需前端补渲染 |
| 对话链路追踪 | 链路流程节点图 | ⚠️ 节点数据具备，需前端补可视化 |

---

## 十三、实施批次与建议

| 批次 | 内容 | 涉及 |
|------|------|------|
| **A 批（纯前端样式/布局）** | 监控实时指标卡+Sparkline 样式壳、服务状态列表与资源使用率卡、告警统计块/级别 tag/状态 pill、事件卡片列表、日志终端样式、链路流程节点图+耗时分解表、流水线步骤时间轴卡、配置中心区块化（热门问题配置样式壳）、备份统计卡/类型 tag、审计展开行 Diff | `monitoring/page.tsx`、`alerts/page.tsx`、`incident/page.tsx`、`logs/page.tsx`、`trace/page.tsx`、`tests/TestCaseTab.tsx`、`pipeline/page.tsx`、`config/page.tsx`、`audit/LogQueryTab.tsx`、`backup/page.tsx`、`globals.css` |
| **B 批（后端补数据）** | 实时指标/服务状态/资源使用率聚合、告警按级别统计、测试套件/基线、流水线 steps、热门问题配置接口、配置列表、备份 stats/download、诊断结构扩展 | `ops.py`、数据库迁移 |
| **C 批（功能闭环）** | 热门问题手动/自动模式切换与实时刷新、版本基线批量执行、流水线重新执行联动、服务诊断弹窗重启、资源趋势实时轮询 | `ops/*/page.tsx`、`ops.py` |

> 每批完成后：前端 `npx tsc` + `next build`，后端 `py_compile`，`docker compose build/up` 重建容器，浏览器强刷验证。
