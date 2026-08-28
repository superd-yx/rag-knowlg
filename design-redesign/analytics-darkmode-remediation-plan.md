# 数据分析模块 + 深色模式局部未生效 整改方案

> 生成时间：2026-08-25 23:55（本地时间）
> 设计稿：`design-redesign/analytics.html`（数据分析 6 页签）、`design-redesign/design-enhance.css`（深色 token）
> 当前实现：`frontend/src/app/analytics/page.tsx`、`frontend/src/components/analytics/CustomDashboardTab.tsx`、`frontend/src/components/chat/*`
> 后端接口：`backend/app/api/v1/analytics.py`
> 目标：① 数据分析模块各页签与设计稿一比一复刻；② 修复深色模式下页面局部样式不生效（重点：智能对话-会话历史），全站统一走设计 token。
> 约定符号：✅已对齐 ｜ ⚠️部分对齐需增强 ｜ ❌缺失/未实现 ｜ 🔵后端需配合 ｜ 📌下钻无数据 ｜ 🌙深色模式问题

---

## 〇、整改总览

| 事项 | 现状（Before） | 设计目标（After） | 优先级 |
|------|---------------|------------------|--------|
| 数据分析-知识分析 | KPI 4 卡已对齐；图表 1/3/4 维度与展示形式不同 | 饼图中心化、类型横向条形、关键词/排行列表化 | P1 |
| 数据分析-对话分析 | 对话趋势 ✅；来源分布维度错误、热门话题/未命中口径不符 | 渠道维度来源、热门话题列表+分页、未命中补命中率/来源 | P1 |
| 数据分析-质量评估 | KPI 8 卡 vs 4 卡、雷达五维不符、缺质量分 | 三线质量趋势、五维雷达、案例列表、质量分排名 | P0 |
| 数据分析-用户活跃 | KPI 5 卡 vs 4 卡且缺环比、缺活跃趋势/排行 | DAU/MAU 双折线、角色饼图、活跃排名、热力图 ✅ | P1 |
| 数据分析-系统指标 | KPI 指标不符、缺可用性/响应趋势、错误口径错误 | API调用量/平均响应/可用性/错误率、响应趋势、错误归因 | P0 |
| 数据分析-自定义看板 | 拖拽画布编辑器，无"我的看板"卡片/创建/导入 | 预设看板 + 我的看板卡片 + 编辑器示意 | P2 |
| 深色模式-智能对话会话历史 | 侧栏/搜索框/条目/批量栏硬编码白底，深色不生效 | 全部走 `--bg-*`/`--text-*`/`--accent-*` 设计 token | P0 |
| 深色模式-其余模块 | chat 气泡/输入框、analytics 自定义看板等硬编码浅色 | 统一 token 化，`[data-theme="dark"]` 全局生效 | P1 |

---

# 第一部分：数据分析模块（analytics）

> 基线差异明细详见既有文档 `design-redesign/analytics-remediation-plan.md`（2026-08-25 20:42 生成），本节为该方案的实施状态盘点 + 差异摘要，避免重复。

## 一、模块结构

- 前端：[analytics/page.tsx L1683-1688](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/analytics/page.tsx#L1683-L1688) 定义 6 个页签：知识分析 / 对话分析 / 质量评估 / 用户活跃 / 系统指标 / 自定义看板
- 自定义看板：[CustomDashboardTab.tsx](file:///d:/trae-code-proj/rag-knowlg/frontend/src/components/analytics/CustomDashboardTab.tsx)
- 后端：`backend/app/api/v1/analytics.py`

## 二、各页签差异对照（实施状态盘点）

### 1. 知识分析（Tab 1）

| 对照项 | 状态 | 说明 / 整改 |
|--------|------|------------|
| KPI 卡片（知识总量/本月新增/检索命中率/知识库数量） | ✅ | 4 卡已对齐，待审批数已移除 |
| KPI sparkline + 环比 | ⚠️ | 仅知识总量/本月新增有；检索命中率、知识库数量需补 spark + delta |
| 图表1 文档类型分布 Pie | ⚠️ | 需换为"知识库条目分布"饼图：中心总数 + 图例含数量与占比 |
| 图表2 近6月知识增长 Column | ⚠️ | 补累计 tag + 脚注 |
| 图表3 知识状态分布 Column | ⚠️ | 换为知识类型构成横向条形（PDF/Word/Excel/QA/其他） |
| 图表4 热门检索关键词 TOP10 柱状图 | ⚠️ | 换为关键词列表（排名+进度条+数量+分页） |
| 底部 知识热度 TOP10 | ⚠️ | 换为热门知识排行列表 |
| 布局 | ⚠️ | 调整为 2×2 图表网格 + 底部排行 |

### 2. 对话分析（Tab 2）

| 对照项 | 状态 | 说明 / 整改 |
|--------|------|------------|
| 对话趋势 | ✅ | Area 双线（总对话 #2D3B5E + 智能对话 #2D6A6A）+ 图例 + "日均 ±x%" tag |
| 满意度趋势 | ⚠️ | 补数据点/数值标签 |
| 对话来源分布 | 🔵 | 换为渠道维度（智能助手/技能调用/Agent执行/API调用/其他）饼图 + 中心/占比图例 |
| 热门话题 | ⚠️ | 换为 TOP10 关键词列表 + 分页 |
| 对话时长分布 | ⚠️ | 补脚注 |
| 未命中问题 | 🔵 | 表格补命中率/来源列 + "共N条"徽标 |
| 布局 | ⚠️ | 调整为 2×2 网格 + 满意度 + 未命中 |

### 3. 质量评估（Tab 3）

| 对照项 | 状态 | 说明 / 整改 |
|--------|------|------------|
| KPI 卡片 | ❌ | 收敛为 4 卡（检索准确率/回答采纳率/溯源覆盖率/幻觉率）仅环比；幻觉率补数据链路 |
| 质量趋势 | ⚠️ | 合并为三线图（准确率/采纳率/幻觉率）+ "整体向好"tag |
| 质量雷达 | 🔵 | 换五维（准确性/完整性/相关性/时效性/可读性）+ 评分图例 + 脚注 |
| 低质量案例 | ⚠️ | 换为案例列表（标题+描述+标签+评分） |
| 知识库质量排名 | 🔵 | 补质量分/检索率/采纳率列 + 分页 |
| TTFT 排行 | ⚠️ | 对齐列口径（平均TTFT/最长TTFT/样本数） |
| 负面反馈 | ⚠️ | 换为卡片流（星级+问题+评论+时间） |

### 4. 用户活跃（Tab 4）

| 对照项 | 状态 | 说明 / 整改 |
|--------|------|------------|
| KPI 卡片 | ⚠️ | 收敛为 4 卡（总用户/日活/周活/月活）+ 环比 |
| 活跃趋势 DAU/MAU | ❌ | 新增双折线图 + tag + 图例值 |
| 用户角色分布 | ⚠️ | Column 换为饼图（中心+占比图例） |
| 活跃用户排名 | ⚠️ | 补部门/活跃度列 + 分页 |
| 使用时段热力图 | ✅ | 7×24 热力图；补色阶图例 + "高峰时段"备注 |
| 活跃用户排行（头像+进度条列表） | ❌ | 新增 |
| 部门活跃度排行/留存率趋势（设计稿无） | ⚠️ | 移除或收敛 |

### 5. 系统指标（Tab 5）

| 对照项 | 状态 | 说明 / 整改 |
|--------|------|------------|
| KPI 卡片 | 🔵 | 换为 API 调用量/平均响应/可用性/错误率（带环比） |
| 响应时间趋势 | ❌ | 新增近30天平均时延折线 + "持续优化"tag |
| 服务调用分布 | ⚠️ | 对齐维度（对话引擎/检索引擎/知识入库/向量库/技能执行/Agent调度） |
| 错误类型分布 | 🔵 | 按业务归因（超时/参数校验/权限不足/服务不可用/其他）+ 分页 |
| 系统资源使用率 | ✅ | CPU/内存/磁盘/网络 进度条 |

### 6. 自定义看板（Tab 6）

| 对照项 | 状态 | 说明 / 整改 |
|--------|------|------------|
| 页面结构 | ⚠️ | 调整为主从结构：说明 + 预设看板 + 我的看板 + 编辑器示意 |
| 预设看板 | ⚠️ | 对齐预设名称与缩略图（运维总览/知识库健康/Agent监控） |
| 我的看板卡片网格 | ❌ | 新增（mini-KPI + mini柱状图 + 查看/编辑/复制/删除） |
| 创建/导入入口 | ❌ | 新增创建看板/导入模板按钮 |
| 编辑器入口 | ⚠️ | 收敛为"进入编辑器"按钮 + 组件库示意（当前为拖拽画布常驻） |
| 双入口互导 | ✅ | 与 /ops/monitor-panel 互导链接、?tab= 直达已实现 |

## 三、后端未实现 / 需新增能力（🔵）

| # | 能力 | 现状 | 整改 |
|---|------|------|------|
| 1 | 对话来源渠道维度 | `/extra` 仅"文件问答/文本问答" | 按渠道（智能助手/技能调用/Agent执行/API调用/其他）统计 |
| 2 | 质量雷达五维 | 仅 hit/adoption/coverage/accuracy/satisfaction | 补 完整性/相关性/时效性/可读性 维度 |
| 3 | 幻觉率 | `hallucination_rate: None` 占位 | 接入评估链路统计 |
| 4 | 知识库质量分/检索率/采纳率 | 仅命中条目数+平均耗时 | 新增计算 |
| 5 | 系统可用性/API调用量/平均响应 | 无对应数据 | 新增统计口径 |
| 6 | 错误类型业务归因 | 仅 HTTP 状态码分类 | 按超时/参数校验/权限不足/服务不可用/其他归因 |
| 7 | 未命中问题命中率/来源 | 仅问题/次数/时间 | 补命中率与来源字段 |

## 四、下钻无数据清单（📌）

前端点击指标卡调 `/analytics/drilldown`，后端仅支持 14 个 metric。以下前端调用的 metric **后端未实现**（返回"未知指标类型"+空列表）：

| 页签 | 卡片 | 前端调用 metric | 后端状态 | 整改 |
|---|---|---|---|---|
| 知识分析 | 本月新增 | `knowledge_month_new` | ❌ 未支持 | 补 metric |
| 知识分析 | 检索命中率 | `knowledge_hit_rate` | ❌ 未支持 | 补 或 前端改走 `quality_hit_rate` |
| 知识分析 | 知识库数量 | `knowledge_total_bases` | ❌ 未支持 | 补 metric |
| 对话分析 | 平均轮次 | `chat_avg_rounds` | ❌ 未支持 | 补 metric |
| 对话分析 | 满意度 | `chat_satisfaction` | ❌ 未支持 | 补 或 改走 `quality_satisfaction` |
| 质量评估 | 回答采纳率 | `quality_adoption` | ❌ 未支持 | 补 metric |
| 质量评估 | 溯源覆盖率 | `quality_coverage` | ❌ 未支持 | 补 metric |

---

# 第二部分：深色模式局部未生效整改

## 五、根因分析

深色模式机制（已就绪）：
- [layout.tsx L92-109](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/layout.tsx#L92-L109) 依据 `useUIStore.theme` 在根元素设置 `data-theme="dark"|"light"`，并切换 antd `darkAlgorithm`
- [globals.css L192-248](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/globals.css#L192-L248) 定义 `[data-theme="dark"]` 下的 `--bg-*`/`--text-*`/`--accent-*`/`--border-*` 设计 token
- [globals.css L385+](file:///d:/trae-code-proj/rag-knowlg/frontend/src/app/globals.css#L385-L510) 对 antd 组件及常见内联色做了 `[data-theme="dark"]` 覆盖

**失效根因**：智能对话模块使用模块级固定浅色常量 [theme.ts CHAT_THEME](file:///d:/trae-code-proj/rag-knowlg/frontend/src/components/chat/theme.ts)（如 `sidebarBg:'#FFFFFF'`、`bubbleAssistantBg:'#FFFFFF'`、`textPrimary:'#1A1A2E'`），被 SessionList/MessageList/ChatInputBar 大量内联引用；且 [SessionList.tsx 内联 `<style>`](file:///d:/trae-code-proj/rag-knowlg/frontend/src/components/chat/SessionList.tsx#L358-L401) 中 `.chat-session-item { background:#FFFFFF }` 与搜索框 `#FFFFFF` 直接覆盖深色样式 → **会话历史侧栏/条目/搜索框/批量栏在深色模式下保持白底**。

## 六、排查范围与逐文件整改清单

> 已核验：HotQuestions.tsx、SourceDrawer.tsx 已用 CSS 变量（自适应，无需改）；analytics/page.tsx 基本用 CSS 变量（无需改）。

### 1. `components/chat/theme.ts` — CHAT_THEME 固定浅色（根因，优先改）🌙

将全部色值改为设计 token 引用（带浅色 fallback，深色自动取 dark token）：

| 常量 | 现值 | 改为 |
|------|------|------|
| primary | `#2D3B5E` | `var(--accent-primary, #2D3B5E)` |
| primaryHover / primaryActive | `#3D4C77` / `#222C48` | `var(--accent-primary-hover, #3D4C77)` / `var(--accent-primary-active, #222C48)` |
| primaryWeak | `#E8EAF0` | `var(--accent-primary-soft, #E8EAF0)` |
| primaryBorder | `#C5CAD8` | `var(--accent-primary-border, #C5CAD8)` |
| sourceChipBg | `#E8EAF0` | `var(--accent-primary-soft, #E8EAF0)` |
| danger / dangerHover / dangerWeak | `#B91C1C` 等 | `var(--status-error, #B91C1C)` / `var(--status-error, #A01919)` / `var(--status-error-bg, #FBECEC)` |
| sidebarBg | `#FFFFFF` | `var(--bg-surface, #FFFFFF)` |
| sidebarBorder | `#E8E6E1` | `var(--border-default, #E8E6E1)` |
| surfaceHover | `#F0EFEB` | `var(--bg-hover, #F0EFEB)` |
| bubbleUserBg | `#2D3B5E` | `var(--accent-primary, #2D3B5E)` |
| bubbleAssistantBg | `#FFFFFF` | `var(--bg-elevated, #FFFFFF)` |
| bubbleBorder | `#E8E6E1` | `var(--border-default, #E8E6E1)` |
| divider | `#F0EEE9` | `var(--border-subtle, #F0EEE9)` |
| textPrimary / textSecondary / textTertiary | `#1A1A2E` / `#5A5A6E` / `#8E8E9E` | `var(--text-primary, #1A1A2E)` / `var(--text-secondary, #5A5A6E)` / `var(--text-tertiary, #8E8E9E)` |
| textInverse | `#FFFFFF` | `var(--accent-on-primary, #FFFFFF)` |

> 说明：`CHAT_THEME` 为 `as const` 字符串常量，改为 `var(--x, fallback)` 字符串后内联 `style`、`<style>` 插值、`boxShadow` 插值均兼容。

### 2. `components/chat/SessionList.tsx` — 会话历史（用户点名的重点）🌙

| 位置 | 现状 | 整改 |
|------|------|------|
| L104 侧栏容器 | `background: CHAT_THEME.sidebarBg`（=#FFFFFF） | 改 token 后自动生效 |
| L126-127 会话历史标题/计数 | `CHAT_THEME.textPrimary/textTertiary` | 改 token 后自动生效 |
| L138 搜索框 | `background: '#FFFFFF'` | 改为 `var(--bg-surface, #FFFFFF)` |
| L323 批量管理底部栏 | `background: '#FFFFFF'` | 改为 `var(--bg-elevated, #FFFFFF)` |
| L360 内联 `<style>` `.chat-session-item` | `background: #FFFFFF` | 改为 `var(--bg-surface, #FFFFFF)`（关键：当前覆盖深色） |
| L363/367/371 条目 hover/选中 | `CHAT_THEME.surfaceHover / primaryWeak` | 改 token 后自动生效 |

### 3. `components/chat/MessageList.tsx` — 消息气泡 🌙

| 位置 | 现状 | 整改 |
|------|------|------|
| L166-168 气泡背景/边框 | `bubbleUserBg`(#2D3B5E)/`bubbleAssistantBg`(#FFFFFF)/`bubbleBorder` | 改 token 后自动生效（深色下助手气泡变 `--bg-elevated`） |
| L182 用户气泡附件 tag | `rgba(255,255,255,0.2)` + `#fff` | 品牌色气泡上保留（深色同样适用），可不改 |
| L393/397/433 内联 `<style>` 分隔线/文本 | `CHAT_THEME.divider / textTertiary` | 改 token 后自动生效 |

### 4. `components/chat/ChatInputBar.tsx` 🌙

| 位置 | 现状 | 整改 |
|------|------|------|
| L450 拖拽/粘贴区 | `background: dragOver ? var(--accent-primary-soft, #E8EAF0) : '#fff'` | `'#fff'` 改为 `var(--bg-surface, #FFFFFF)` |
| L729 颜色/状态色块 | `background: '#fff'` | 改为 `var(--bg-elevated, #FFFFFF)` |

### 5. `components/analytics/CustomDashboardTab.tsx` 🌙

| 位置 | 现状 | 整改 |
|------|------|------|
| L327-328 预览项 | `background: '#fff'` / `border: '1px solid #f0f0f0'` | 改为 `var(--bg-surface, #FFFFFF)` / `var(--border-subtle, #F0F0F0)` |
| L352 画布项 | `background: '#fff'` | 改为 `var(--bg-surface, #FFFFFF)` |

### 6. 验证与回归

- `components/chat/HotQuestions.tsx`、`SourceDrawer.tsx`：已用 `var(--bg-surface/#border-default)` 等，**无需改**（避免误报）
- `app/analytics/page.tsx`：KPI/图表用 CSS 变量，**无需改**（深色自适应）
- 需回归确认：chat 页全部交互（会话选中/置顶/批量管理、消息气泡、来源 chip、输入框拖拽区）在浅色/深色下均正常

---

## 七、实施批次与建议

| 批次 | 内容 | 涉及 |
|------|------|------|
| **A 批（深色模式优先，P0）** | ① CHAT_THEME 全量 token 化（theme.ts）→ 会话历史/气泡/输入框随深色自动生效；② SessionList 搜索框/批量栏/内联 style 硬编码 `#FFFFFF` 改 token；③ ChatInputBar 两处 `#fff`、CustomDashboardTab 三处 `#fff` | `theme.ts`、`SessionList.tsx`、`MessageList.tsx`、`ChatInputBar.tsx`、`CustomDashboardTab.tsx` |
| **B 批（数据分析-纯前端样式/布局）** | 知识分析 2×2 图表换型+sparkline/环比、对话满意度补标签、质量/用户/系统页签图表对齐、未命中/排名列表化、自定义看板"我的看板"卡片 | `analytics/page.tsx`、`CustomDashboardTab.tsx`、`globals.css` |
| **C 批（数据分析-后端补数据）** | 渠道维度来源、五维质量评分、幻觉率、知识库质量分/检索率/采纳率、未命中命中率/来源、系统可用性/API调用量、错误归因 | `analytics.py` |
| **D 批（下钻补齐）** | drilldown 补 7 个 metric（knowledge_month_new 等），或前端改走已有 metric | `analytics.py`、`analytics/page.tsx` |

> 每批完成后：前端 `node node_modules/typescript/bin/tsc --noEmit` + `node node_modules/next/dist/bin/next build`，后端 `python -m py_compile`，`docker compose build frontend && docker compose up -d frontend` 重建容器，浏览器强刷验证（浅色/深色各一遍）。
