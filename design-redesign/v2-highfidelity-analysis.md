# v2 高保真设计稿解读与当前项目差异分析

> 数据范围：`design-redesign/`（设计稿） vs `frontend/src/`（当前实现）
> 设计文件：`design-system.css`、`components.css`、`design-enhance.css` 及相关页面 HTML
> 说明：设计稿为静态高保真（HTML/CSS/mock 数据），当前项目为 React/Next.js 实际工程。

---

## 目录
1. [设计样式风格标准](#一设计样式风格标准)
2. [各页面功能点](#二各页面功能点)
3. [当前项目实现现状](#三当前项目实现现状)
4. [差异对比清单](#四差异对比清单)
5. [优先级建议](#五优先级建议)

---

## 一、设计样式风格标准

整体风格：**浅色商务风（Light Business Aesthetic）**，明确为「企业智能助手 RAG 平台」设计，基调偏低调商务、重视信息密度与可读性。

### 1.1 设计 Token（design-system.css `:root`）

**配色**
| 类别 | 取值 |
|------|------|
| 画布底色 `--bg-canvas` | `#FAFAF8`（米白） |
| 表面色 `--bg-surface` | `#FFFFFF` |
| 弱底色 `--bg-subtle` | `#F5F4F1` |
| 侧边栏 `--bg-sidebar` | `#F8F7F4` |
| 主色 `--accent-primary` | `#2D3B5E`（深墨蓝） |
| 主色 hover / active | `#3D5080` / `#1E2A45` |
| 辅助金 `--accent-gold` | `#B7791F` |
| 辅助青 `--accent-teal` | `#2D6A6A` |
| 成功 / 警告 / 错误 / 信息 | `#2D6A4F` / `#B7791F` / `#B91C1C` / `#2D4A7E` |
| 密级：公开/内部/机密/绝密 | 绿 / 蓝 / 金 / 红 四档 |
| 主文本 / 次 / 弱 | `#1A1A2E` / `#5A5A6E` / `#8E8E9E` |

**暗色模式（design-enhance.css `[data-theme="dark"]`）**
- 画布 `#14141F`、表面 `#1E1E2C`、侧边栏 `#1A1A26`
- 主色提亮为 `#5C6FA8`，文本 `#E8E8F0`，并针对审批标签/搜索标签/通知标签/Agent 任务标签/差异高亮做了硬编码色覆盖。

**字体**
- 展示字体 `--font-display`：`Source Serif 4 / Noto Serif SC`（衬线，用于标题）
- 正文字体 `--font-body`：`Plus Jakarta Sans / Noto Sans SC`
- 等宽字体 `--font-mono`：`JetBrains Mono / SF Mono / Consolas`
- 字号阶：11/12/13/14/16/18/22/28/36px；基础字号 13px，根字号 14px
- 数字默认 `tabular-nums`（对齐）

**间距 / 圆角 / 阴影**
- 4px 基准间距阶（4/8/12/16/20/24/32/40/48/64px）
- 圆角：4/8/12/16/20/9999px
- 阴影 xs~xl 五档，聚焦态用 `--shadow-focus`（0 0 0 3px 主色 12%）

**布局**
- 侧边栏宽 248px，折叠后 64px
- 顶栏高 56px，内容区 padding 32px，最大内容宽 1440px，卡片 padding 24px

**动效**
- `--transition-fast/base/slow`：120/200/320ms cubic-bezier(0.4,0,0.2,1)
- `--stagger-1..6`：60~360ms 交错了延迟
- 关键帧：fadeUp / fadeIn / pulse / spin / dotBounce

### 1.2 共享组件（components.css）
- **布局外壳**：`.app-shell` + `.main-area`
- **侧边栏**：`.sidebar` 支持折叠（collapse-btn，折叠时仅留图标）
- **顶栏**：`.topbar` + `.topbar-breadcrumb` 面包屑 + `.topbar-right`
- **搜索框**：`.search-box` + `.search-kbd`（键盘提示 Ctrl+K）
- **图标按钮**：`.icon-btn` + `.icon-btn-badge`（红点徽章）
- **用户头像**：`.user-avatar`
- **按钮**：`.btn-primary / btn-ghost / btn-danger / btn-text / btn-sm / btn-icon-only`
- **卡片**：`.card` + `.card-hover`
- **表格**：`.data-table`（hover 显示行内操作 `.row-actions`）
- **标签药丸**：`.tag-*`、`.pill-*`、`.cls-*`（密级）
- **表单**：`.input`、`.input-underline`、`.input-group`、`.select`
- **Tab**：`.tabs` + `.tab-item.active`
- **统计卡片**：`.stat-card` + `.stat-card-delta.up/down/flat`
- **网格**：`.grid-2/3/4/5`
- **分页**：`.pagination`（页码/每页条数/跳页）
- **加载态**：`.spinner`、`.typing-dots`
- **头像堆叠**：`.avatar-stack`

### 1.3 v2.1 状态设计与动效规范（design-enhance.css）
- **空状态**：`.empty-state-v2`（图标 + 标题 + 描述 + 操作）+ 变体 `search`
- **加载状态**：`.loading-state`
- **错误状态**：`.error-state`（等宽字体错误码）
- **Toast**：`.toast-success/error/info`
- **引导提示**：`.guide-tip`、`.onboarding-banner`、`.steps-dots`
- **动效工具类**：`.mo-fade-up / mo-scale-in / mo-slide-in-* / mo-lift / mo-press`、骨架 `.skeleton`、呼吸 `.mo-breathe`

---

## 二、各页面功能点

> 设计稿共约 15 个 HTML 页面 + 3 个 CSS 层。以下为逐页功能点。

### 2.1 智能对话（chat.html + chat-welcome.html）
- **三栏布局**：会话列表 / 消息区 / 溯源面板
- 顶栏共享组件：全局搜索（Ctrl+K）、通知中心、租户切换、用户菜单、主题切换
- **会话列表**：搜索框、新建对话、会话分组（今天/昨天/更早/置顶）、置顶标识、预览
- **欢迎页**（chat-welcome.html）：品牌 Logo + 个性化欢迎语、2×2 快速入口（文档摘要/数据分析/知识检索/Agent 任务）、热门问题卡片、底部引导
- **消息区**：消息气泡、来源引用 chips、操作按钮、typing 指示器、生成中/进度卡片、消息引用回复、附件上传
- **溯源面板**：文档来源卡片、标签、预览、相似度分数条
- 参与者展示：单人模式（AI + 当前用户头像堆叠）

### 2.2 数据看板（analytics.html）
- **6 个主 Tab**：知识分析 / 对话分析 / 质量评估 / 用户活跃 / 系统指标 / 自定义看板
- **日期范围选择器**（今天/近7天/近30天/近90天/自定义）
- **KPI 统计卡片**（可点击下钻弹窗）
- **新增数据区块**：热门知识排行、满意度趋势折线、未命中问题表、TTFT TOP、负面反馈列表
- **运营周报导出抽屉**：报表周期（周/日/月）、时间范围、数据范围多选、模板选择、导出格式（docx/pptx/pdf/png）、包含内容勾选、历史周报列表

### 2.3 运维管控（ops.html）
- **10 个 Tab**（监控/诊断/管理三组）：运维监控、告警中心、事件管理、日志搜索、对话链路追踪、自动化测试、CI/CD 流水线、配置中心、审计日志、备份管理
- **审计日志 6 子 Tab**：日志查询 / 实时监控（SSE）/ 异常检测 / 操作回放 / 合规报表 / 保留策略
- **配置中心**：Prompt 模板编辑器（检索改写/答案生成/摘要生成/问答匹配）+ 热门问题手动/自动双模式
- **监控**：Grafana 仪表盘入口（4 预设面板）
- **服务诊断**：诊断弹窗（健康检查/依赖/错误日志）
- **链路追踪**：节点详情抽屉（输入/输出/日志/性能）
- **告警测试**：测试告警表单

### 2.4 知识管理（knowledge.html）
- **Tab**：知识条目 / 知识库管理 / 问答对
- 筛选：标题搜索、类型、密级（四档）、状态
- 知识条目表格：文件类型图标、标题、知识库、类型 badge、密级标签、更新时间、操作（含行内操作）
- 知识库卡片概览：名称、分类标签、密级、条目数

### 2.5 技能市场（skill-market.html）
- **5 Tab**：市场 / 我的技能 / 我的收藏 / 模板库 / 执行历史
- 市场卡片网格 + 分页；执行历史 + 分页
- **Prompt 编辑器**：模板内容多行输入 + 变量列表 + 预览 + 执行步骤配置
- **版本历史**：版本号 / 更新内容 / 发布时间 / 状态 / 回滚

### 2.6 Agent 市场（agent-market.html）
- **3 Tab**：市场 / 我的 Agent / 会话记录
- 过滤栏 + Agent 卡片（状态、书签、描述、步骤流程、数据源 pill）
- 右侧详情抽屉（默认隐藏，点击滑入）
- **任务类型标签**（7 种类型各一色）
- **调度配置**：周一至周日选择器 + 执行时间 + 调度开关 + 下次执行时间
- **Docx 模板选择**（data_report 类型）

### 2.7 审批工作台（approval.html）
- **5 Tab**：待审批 / 我的提交 / 审批历史 / 审批统计 / 租户申请
- 统计概览条、表格工具栏、筛选、类型标签、申请人单元格、行操作（通过/拒绝/详情）、右侧详情抽屉

### 2.8 系统管理（admin.html）
- **7 Tab**：用户 / 角色 / 租户 / 配置 / 安全 / 集成 / 操作日志
- 两列设置布局；用户表格 + 搜索 + 筛选
- 角色条件渲染（tenant_admin 3 Tab，super_admin 7 Tab）
- 租户管理详情（成员/配额进度条）、用户导入导出、嵌入/图谱重建、登录日志合并到操作日志

### 2.9 登录 / 注册 / 个人资料 / 安全设置
- **login.html**：分屏布局（左品牌区）含账单，右登录表单、SSO/MFA 说明
- **register.html**：分屏布局，注册表单（用户名/邮箱/密码/确认/邀请码）
- **profile.html**：左侧个人导航（资料/安全/通知/偏好）+ 头像上传 + 基本信息表单
- **security.html**：MFA 二维码 + 恢复码 + 设备会话列表（踢出）+ 密码修改

### 2.10 导览
- **index.html**：Hero + 设计系统说明（色彩/排版）+ 页面入口网格

---

## 三、当前项目实现现状

| 模块 | 当前实现（frontend/src） |
|------|------------------------|
| 顶栏 | `layout-dashboard.tsx` 已含 `TenantSwitcher` + `GlobalSearch` + `NotificationCenter`；主导航按「工作台/知识资产/运营治理/系统管控」分组 |
| 智能对话 chat | 三栏结构、消息列表、溯源、附件、引用、进度卡片、会话分组/置顶、欢迎页均已落地 |
| 数据看板 analytics | 主 Tab（知识库概览/对话/质量/用户/系统监控）、日期范围选择、刷新、导出、对比分析、KPI 下钻、**Tab 可自定义显示与排序** |
| 知识 knowledge | 知识条目/知识库管理/问答对 + 密级筛选、版本、预览 |
| 技能 skill-market | 技能市场/我的技能等 Tab，含「AI 生成」按钮；收藏逻辑已有（listFavorites/toggleFavorite），但**非独立「我的收藏」Tab 页面** |
| Agent agent-market | 市场/我的 Agent/会话记录 + 详情抽屉 |
| 审批 approval | 待审批/我的提交/审批历史/统计概览（4 Tab） |
| Ops 审计 | `ops/audit/page.tsx` 已拆为 **6 子 Tab**（日志查询/实时监控/异常检测/操作回放/合规报表/保留策略） |
| 系统管理 admin | 含租户管理、配置等 Tab（具体子 Tab 数需以代码为准） |
| Ops 其他 | monitor-panel / monitoring / pipeline / backup / trace / incident / test-cases / alerts 等多子目录均存在 |

---

## 四、差异对比清单

> 设计稿为「功能目标」，当前项目为「已实现状态」。差异分为三类：
> ✅ 已对齐　｜　⚠ 部分对齐/需增强　｜　❌ 未实现/缺失

| 差异项 | 设计稿 | 当前项目 | 状态 |
|--------|--------|----------|------|
| 顶栏全局搜索 / 通知 / 租户切换 | 有 | 有 | ✅ 已对齐 |
| Chat 欢迎页 / 附件 / 引用 / 进度卡片 / 会话分组置顶 | 有 | 有 | ✅ 已对齐 |
| Ops 审计 6 子 Tab | 有 | 有 | ✅ 已对齐 |
| Analytics 日期选择 / Tab 自定义 / KPI 下钻 | 有 | 有 | ✅ 已对齐（Tab 自定义已实现） |
| Ops 其他子模块（监控/告警/事件/日志/追踪/测试/CI/CD/备份/配置/异常/回放/报表/保留） | 有 | 已有对应 route | ✅ 基本对齐 |
| **Skill Market「我的收藏」独立 Tab** | 有（第 3 Tab） | 有独立「我的收藏」Tab（`key="favorites"`） | ✅ 已对齐 |
| **Skill Prompt 编辑器 / 版本历史** | 有 | 另有 `SkillPromptEditor` 组件、`setVersions` 逻辑 | ✅ 基本对齐（颗粒度以代码为准） |
| **Skill Market 技能模板 Tab** | 有（第 4 Tab） | 有「技能模板」Tab（`key="templates"`） | ✅ 已对齐 |
| **Skill「AI 生成」按钮** | 设计稿无 | 代码已有（`SKILL_GENERATE` 后端 + 弹窗） | ⚠ 设计稿落后于代码（代码更超前） |
| **Approval「租户申请」第 5 Tab** | 有 | 有（`key="tenant_apps"` + `TenantApplicationsPanel`） | ✅ 已对齐 |
| **Agent 任务类型标签 / 数据源类型 / 调度配置 / Docx 模板选择** | 有 | 详情抽屉有，标签/调度/模板颗粒度需确认 | ⚠ 需确认/增强 |
| **Admin 角色条件渲染**（tenant_admin 3 Tab，super_admin 7 Tab） | 有 | 有：当前 Tab 为「用户管理/角色权限/租户设置或管理/系统配置/用户活动」，用 `isTenantAdmin` 区分租户 Tab | ✅ 已对齐（角色区分）／Tab 数量 5，少于设计 7 |
| **Admin「安全 / 集成 / 操作日志」Tab** | 有（7 Tab 规划） | 当前为「系统配置 / 用户活动」，无独立「安全 / 集成」Tab | ⚠ 差异（设计为规划性 Tab，代码聚焦在既有能力） |
| **Admin 用户导入导出 / 嵌入图谱重建** | 有 | 后端有接口，前端入口需确认 | ⚠ 需确认 |
| **Admin 登录日志合并到操作日志** | 有规划 | 需确认 | ⚠ 需确认 |
| **运营周报导出抽屉**（周期/模板/格式/历史） | 有 | 有：`analytics/page.tsx` 已实现抽屉（daily/weekly/monthly + 历史周报） | ✅ 已对齐 |
| **register / profile / security 页面** | 有设计稿 | `frontend/src/app/` 有 register/profile/security 目录 | ✅ 页面存在，与设计稿一致性需比对 |
| **暗色模式** | 有完整 Token + 硬编码色修正 | 需确认是否全站生效 | ⚠ 需确认 |
| **状态组件规范**（空/加载/错误/Toast/引导） | 有 v2.1 规范 | 需确认对应用例覆盖 | ⚠ 需确认 |

### 明确的差距与缺口（建议优先处理）
> 经核实，若干原以为缺失的功能（Skill「我的收藏/技能模板」Tab、Approval「租户申请」Tab、运营周报导出、审计 6 子 Tab）实际**均已实现**。剩余真实差距如下：

1. **Skill「AI 生成」按钮** —— 代码已实现，但设计稿（skill-market.html）未包含该方案，设计稿需同步补录。
2. **Admin Tab 结构** —— 设计规划 7 Tab（含安全/集成），代码当前 5 Tab（用户管理/角色权限/租户/系统配置/用户活动），无独立「安全 / 集成」Tab。需确认安全策略/集成管理归属（此前文档已建议「保留但标注待实现」）。
3. **Agent 市场颗粒度** —— 任务类型彩色标签、数据源类型图标、周调度配置、Docx 模板选择器具体落地程度需逐项核对。
4. **Admin 用户导入导出 / 嵌入图谱重建** —— 后端有接口，需确认前端是否有操作入口。
5. **暗色模式 / v2.1 状态组件** —— 设计稿定义了完整规范，需核对当前 React 工程全站覆盖度（是否所有页面支持主题切换、空/加载/错误/Toast 是否按规范落地）。
6. **register / profile / security** —— 页面存在，但与设计稿（MFA 二维码+恢复码+设备会话、头像上传、分屏注册表单）的一致性需逐项对齐。
7. **登录日志合并到操作日志** —— 设计为规划项，需确认代码是否已按「操作类型=login」子集化展示。

---

## 五、优先级建议

- **P0（业务完整性）**：核对并补齐 Skill「AI 生成」设计稿方案；确认 Agent 市场（任务类型标签/调度/Docx 模板）颗粒度；确认 Admin 用户导入导出与嵌入/图谱重建前端入口。
- **P1（增强一致性）**：Admin 角色条件渲染下的 Tab 归位（安全/集成是否落地为独立 Tab）；login 日志合并到操作日志。
- **P2（体验/规范）**：暗色模式全站统一；v2.1 空/加载/错误/Toast 状态组件按规范落地；register/profile/security 与设计稿逐项对齐。

---

### 附：设计稿文件清单
- 样式层：`design-system.css`、`components.css`、`design-enhance.css`
- 页面：`index.html`、`login.html`、`register.html`、`chat.html`、`chat-welcome.html`、`knowledge.html`、`analytics.html`、`ops.html`、`skill-market.html`、`agent-market.html`、`approval.html`、`admin.html`、`profile.html`、`security.html`、`design-enhance.html`
- 既有分析：`enhancement-spec.md`（功能增强规格）、`gap-analysis.md`（差异分析）