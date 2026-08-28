# 项目功能与高保真设计差异分析报告

> 基于对 `frontend/src/` 和 `backend/app/` 全量代码的深度审查，对比 `design-redesign/` 高保真设计稿

---

## 一、设计稿缺失的页面（代码有，设计无）

### 1. 注册页 `/register`
- **代码状态**：`frontend/src/app/register/page.tsx` 已实现
- **设计稿**：无 `register.html`
- **建议**：**新增设计稿**。企业级注册页应与登录页风格统一，支持邀请码注册

### 2. 个人资料页 `/profile`
- **代码状态**：`frontend/src/app/profile/page.tsx` 已实现，含头像上传、个人信息编辑
- **设计稿**：无 `profile.html`
- **建议**：**新增设计稿**。个人资料页放在用户头像下拉菜单中，含头像、基本信息、密码修改

### 3. 安全设置页 `/security`
- **代码状态**：`frontend/src/app/security/page.tsx` 已实现，含 MFA 启用、设备会话管理
- **设计稿**：无 `security.html`
- **建议**：**新增设计稿**。安全设置含 MFA 二维码、恢复码、设备列表、会话踢出

### 4. 系统设置页 `/settings`
- **代码状态**：`frontend/src/app/settings/page.tsx` 占位实现（4 Tab：通用/邮件/SSO/LDAP）
- **设计稿**：无 `settings.html`
- **建议**：**暂不新增**。当前代码仅为占位，功能未实现，设计稿可后续补充

---

## 二、设计稿缺失的功能模块（代码有，设计无）

### Chat 模块缺失功能
| 功能 | 代码位置 | 设计稿状态 | 建议 |
|------|----------|-----------|------|
| **附件上传** | `chat/page.tsx` L251 attachment_ids | 缺失 | **增强**：输入栏需增加附件上传按钮和已上传文件列表 |
| **消息引用** | `chat/page.tsx` L251 quoted_message_id | 缺失 | **增强**：消息气泡需支持引用回复展示 |
| **进度卡片** | `components/chat/ProgressCard.tsx` | 缺失 | **增强**：多文档处理时展示进度条卡片 |
| **推广弹窗** | `components/chat/PromoteModal.tsx` | 缺失 | **可删减**：非核心功能，可后续迭代 |
| **会话分组/置顶** | `components/chat/sessionGroups.ts` | 缺失 | **增强**：会话列表需支持分组和置顶标识 |
| **全局搜索** | `components/common/GlobalSearch.tsx` | 缺失 | **增强**：顶栏需增加全局搜索入口 |
| **通知中心** | `components/common/NotificationCenter.tsx` | 缺失 | **增强**：顶栏需增加通知铃铛图标和下拉面板 |
| **租户切换** | `components/common/TenantSwitcher.tsx` | 缺失 | **增强**：顶栏需增加租户切换器（多租户用户） |

### Knowledge 模块缺失功能
| 功能 | 代码位置 | 设计稿状态 | 建议 |
|------|----------|-----------|------|
| **文件预览** | `components/knowledge/FilePreview.tsx` | 缺失 | **增强**：知识条目需支持点击预览文档内容 |
| **版本差异查看器** | `components/knowledge/VersionDiffViewer.tsx` | 缺失 | **增强**：版本对比需展示内容差异（已在 approval 中实现） |

### Skill Market 模块差异
| 功能 | 代码实际 Tab | 设计稿 Tab | 建议 |
|------|-------------|-----------|------|
| **我的收藏** | ✅ 有（第3个Tab） | ❌ 缺失（设计只有4 Tab 无收藏） | **增强**：设计稿需增加"我的收藏"Tab |
| **技能 Prompt 编辑器** | `components/skill/SkillPromptEditor.tsx` | 缺失 | **增强**：技能创建/编辑需展示 Prompt 配置区域 |
| **技能版本管理** | `skill-market/page.tsx` setVersions | 缺失 | **增强**：技能详情需展示版本历史 |

### Agent Market 模块差异
| 功能 | 代码实际 | 设计稿 | 建议 |
|------|---------|--------|------|
| **任务类型** | 7种(free_qa/multi_doc_summary/compare_analysis/fault_diagnosis/data_report/report_generate/single_skill) | 未展示 | **增强**：Agent 卡片需展示任务类型标签 |
| **数据源类型** | 8种(postgres/http_api/mysql/oracle/mongodb/elasticsearch/hdfs/orm) | 仅提到"数据源" | **增强**：数据源配置需展示类型选择器 |
| **调度配置** | 周一到周日调度 + 步骤流程 | 有步骤流程但无调度 | **增强**：Agent 详情需增加调度配置（周计划选择器） |
| **Docx 模板** | `docxTemplates` 选择器 | 缺失 | **增强**：data_report 类型需关联 Docx 模板选择 |

### Approval 模块差异
| 功能 | 代码实际 Tab | 设计稿 Tab | 建议 |
|------|-------------|-----------|------|
| **租户申请** | ✅ 有（第5个Tab） | ❌ 缺失（设计只有4 Tab） | **增强**：设计稿需增加"租户申请"Tab |

### Analytics 模块差异
| 功能 | 代码实际 | 设计稿 | 建议 |
|------|---------|--------|------|
| **Tab 可定制化** | ✅ 用户可选择显示哪些 Tab + 排序 | ❌ 无此功能 | **增强**：增加 Tab 自定义按钮 |
| **下钻详情** | `DrilldownModal` 点击 KPI 下钻 | 缺失 | **增强**：KPI 卡片需支持点击下钻 |
| **日期预设** | 今天/7天/30天/90天 | 缺失 | **增强**：增加日期范围快速选择器 |
| **热门知识** | hot_knowledge 接口 | 缺失 | **增强**：知识分析增加热门知识排行 |
| **未命中问题** | missed_questions 接口 | 缺失 | **增强**：对话分析增加未命中问题列表 |
| **TTFT 分析** | ttft_top 接口 | 缺失 | **增强**：质量分析增加首字耗时 TOP |
| **负面反馈** | negative_feedback 接口 | 缺失 | **增强**：质量分析增加负面反馈列表 |
| **满意度趋势** | satisfaction_trend 接口 | 缺失 | **增强**：对话分析增加满意度趋势折线 |

### Admin 模块差异
| 功能 | 代码实际 | 设计稿 | 建议 |
|------|---------|--------|------|
| **角色条件渲染** | tenant_admin 只看到3 Tab，super_admin 看到全部5 Tab | 无条件区分 | **增强**：设计需考虑角色权限差异 |
| **租户管理** | `TenantManagement` 组件（超级管理员） | 设计有但内容简单 | **增强**：增加租户 CRUD + 成员管理 + 配额管理 |
| **租户自服务** | `TenantAdminSelfDashboard` 组件（租户管理员） | 缺失 | **增强**：租户管理员视角的自服务面板 |
| **用户导入导出** | `/admin/users/export` + `/admin/users/import` | 缺失 | **增强**：用户管理增加批量导入导出 |
| **热问配置** | `/admin/chat-config/hot-questions` | 已移到 ops 配置中心 | **建议保留在 admin**：热问配置属于系统管理范畴 |
| **嵌入重建** | `/admin/rebuild-embeddings` | 缺失 | **增强**：增加向量重建操作入口 |
| **图谱重建** | `/admin/rebuild-graphs` | 缺失 | **增强**：增加知识图谱重建入口 |

### Ops 模块差异
| 功能 | 代码实际 | 设计稿 | 建议 |
|------|---------|--------|------|
| **审计 6 子 Tab** | 日志查询/实时监控/异常检测/操作回放/合规报表/保留策略 | 设计只有简单日志表格 | **大幅增强**：审计日志需拆为 6 个子 Tab |
| **测试 2 子 Tab** | 测试运行/测试用例 | 设计已有双栏 | **已对齐** |
| **配置中心** | Prompt 模板 + 对话配置 | 设计有系统配置 + 热问配置 | **增强**：增加 Prompt 模板编辑器 |
| **服务诊断** | `services/{name}/diagnose` + `NodeDiagnoseModal` | 缺失 | **增强**：服务列表增加诊断按钮和弹窗 |
| **链路追踪** | `TraceFlowDrawer` + `TraceFlowPanel` + `TraceNode` | 设计有简化版 | **增强**：追踪需支持节点详情抽屉 |
| **Grafana 集成** | `monitoring/grafana-dashboards` 接口 | 缺失 | **增强**：监控页增加 Grafana 面板入口 |
| **LoRA 导出** | `/ops/lora/export` 接口 | 缺失 | **可删减**：非核心功能，可后续迭代 |
| **告警测试** | `/ops/monitoring/test-alert` 接口 | 缺失 | **增强**：告警中心增加测试告警按钮 |
| **审计实时流** | `/ops/audit/stream` + `/ops/audit/alerts/stream` (SSE) | 缺失 | **增强**：实时监控支持 SSE 流式更新 |

---

## 三、设计稿可删减的功能

### 1. 运维管控 - 自定义面板（已移除）
- **状态**：已从 ops.html 移除，迁移到 analytics.html
- **理由**：自定义看板是数据可视化功能，归属数据看板模块更合理

### 2. 系统管理 - 部门组织 Tab
- **代码状态**：后端有 `user_department` 迁移（0033），但前端无独立部门管理页面
- **设计稿**：admin.html 有完整的组织架构树
- **建议**：**保留但简化**。部门作为用户属性字段即可，无需独立 Tab，可合并到用户管理中

### 3. 系统管理 - 安全策略 Tab
- **代码状态**：`/security` 是独立页面，不在 admin Tab 内
- **设计稿**：admin.html 有安全策略 Tab
- **建议**：**保留**。安全策略放在 admin 中更合理（当前代码分散在多个页面）

### 4. 系统管理 - 集成管理 Tab
- **代码状态**：后端无集成管理 API，`/settings` 页面有 SSO/LDAP 占位
- **设计稿**：admin.html 有 6 个集成卡片
- **建议**：**保留但标注"待实现"**。集成管理是合理的功能规划

### 5. 系统管理 - 登录日志 Tab
- **代码状态**：后端 audit_middleware 记录登录日志，但无独立登录日志 API
- **设计稿**：admin.html 有登录日志表格
- **建议**：**合并到操作日志**。登录日志是操作日志的子集，无需独立 Tab

---

## 四、需要大幅增强的设计稿

### 优先级 P0（核心功能缺失）

1. **Chat 页顶栏**：增加全局搜索 + 通知中心 + 租户切换器
2. **Chat 输入栏**：增加附件上传 + 消息引用
3. **Chat 会话列表**：增加分组/置顶标识
4. **Analytics 全模块**：增加日期范围选择器 + Tab 自定义 + KPI 下钻
5. **Analytics 知识分析**：增加热门知识排行
6. **Analytics 对话分析**：增加满意度趋势 + 未命中问题
7. **Analytics 质量分析**：增加 TTFT TOP + 负面反馈列表
8. **Ops 审计日志**：从单一表格拆为 6 子 Tab（日志/实时/异常/回放/报表/保留）
9. **Ops 配置中心**：增加 Prompt 模板编辑器
10. **Ops 监控**：增加 Grafana 面板入口 + 服务诊断弹窗

### 优先级 P1（重要功能增强）

11. **Skill Market**：增加"我的收藏"Tab
12. **Skill Market**：技能详情增加 Prompt 编辑器 + 版本历史
13. **Agent Market**：Agent 卡片增加任务类型标签
14. **Agent Market**：Agent 详情增加调度配置（周计划）+ Docx 模板选择
15. **Approval**：增加"租户申请"Tab
16. **Admin**：增加租户管理详情（成员/配置/配额）+ 用户导入导出 + 嵌入/图谱重建
17. **Ops 链路追踪**：增加节点详情抽屉（TraceFlowDrawer）
18. **Ops 告警中心**：增加测试告警按钮

### 优先级 P2（新增页面）

19. **register.html**：注册页设计
20. **profile.html**：个人资料页设计
21. **security.html**：安全设置页设计

---

## 五、信息架构重组建议（更新版）

### 侧边栏 4 组结构（已实现，需微调）

```
工作台
  ├── 智能对话
  └── 数据看板（含自定义看板 Tab）

知识资产
  ├── 知识管理
  ├── 技能市场（增加"我的收藏"Tab）
  └── Agent 市场（增加任务类型/调度/Docx 展示）

运营治理
  ├── 审批工作台（增加"租户申请"Tab）
  └── 运维管控（审计拆6子Tab，配置增加Prompt编辑）

系统管控
  ├── 系统管理（合并登录日志到操作日志）
  ├── 个人资料 ← 新增入口
  └── 安全设置 ← 新增入口
```

### 顶栏统一组件（所有内页共享）
```
[☰ 折叠] [🔍 全局搜索]          [🔔 通知中心] [🏢 租户切换] [👤 用户菜单]
```

---

## 六、总结

| 维度 | 数量 |
|------|------|
| 设计稿缺失的页面 | 3 个（register/profile/security） |
| 设计稿缺失的功能 | 30+ 项 |
| 可删减/合并的功能 | 5 项 |
| 需大幅增强的模块 | 5 个（Chat/Analytics/Ops审计/Ops配置/Skill Market） |
| 信息架构微调 | 3 处（收藏Tab/租户申请Tab/登录日志合并） |

**核心结论**：设计稿的视觉风格和基础布局已就位，但功能覆盖度约为实际代码的 **60%**。主要差距在：
1. **顶栏共享组件**完全缺失（搜索/通知/租户切换）
2. **Analytics** 缺少大量数据维度和交互（下钻/日期/自定义）
3. **Ops 审计**需要从 1 个 Tab 拆为 6 个子 Tab
4. **Chat** 缺少附件/引用/进度等交互功能
5. **Agent Market** 缺少调度/数据源类型/Docx 模板展示
