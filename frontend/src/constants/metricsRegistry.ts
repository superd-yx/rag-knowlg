/**
 * 指标字典（metric registry）—— 数据看板业务指标口径的单一权威来源
 *
 * 对应方案 `docs/analytics-dashboard-remediation-plan.md` 的 S2（口径统一 + 数据字典）、§6.1（口径版本化 + 数据质量校验）与 S6（联动与预警）。
 *
 * 轻量落地约定（不建表，复用 governance_rules 的版本化语义）：
 * 1. 版本化：每条条目带 `version`。当「口径公式 formula」或「数据来源 data_source」变更时必须 version+1，
 *    旧版本不再改动唯一主指标口径，避免"定义漂移"；历史口径如需回看由后端 governance_rules 承担。
 * 2. 质量标记：当「分母为 0 / 样本过小 / 取数失败」时前端渲染 `--` 而非 0 或误导数值（与方案 S5、§6.1 协同）。
 *    `resolveQuality` / `resolveValue` 支持依据后端 quality 标记（'ok' | 'low' | 'na'）决定是否渲染 `--`。
 * 3. 别名：`alias` 中列出的同义 metric_code 在业务上指向同一指标，唯一主指标名以该条目 key 为准（如 hit_rate）。
 * 4. 告警阈值（S6）：`alert_*` 为可配置阈值规则的**默认值**，写入后端 ops_config（category=dashboard_alerts）
 *    后可被用户按租户覆盖。比率类 threshold 为 0-1 小数（与 value 原始值一致），计数类（如 missed_count）为条数。
 *    空值/数据不足（quality=low|na）时不触发越阈误报，沿用 `--` 语义。
 * 5. 权限可见性（S9）：条目带 `permission` 等级（public < business < confidential < admin）。
 *    被过滤的指标**不渲染**（隐藏整卡/区块，而非显示空值或 0）；按 `角色 / 租户` 控制系统监控外的敏感指标暴露。
 *    `isMetricVisible(metricCode, role)` 供看板 KPI / 区块渲染判断；`canAccess(permission, role)` 供无从映射的敏感区块复用。
 */

/** 数据质量标记：ok 正常；low 样本过小/质量受限；na 无数据/分母为 0/取数失败 */
export type MetricQuality = 'ok' | 'low' | 'na';

/**
 * 指标可见性等级（S9）。
 * 顺序由低到高：public < business < confidential < admin。
 * - public：所有角色可见（默认值，无需显式标注）。
 * - business：业务/体验聚合指标，普通业务用户可见。
 * - confidential：租户级敏感数据（如反馈/采纳/用户级明细），需 tenant_admin 及以上。
 * - admin：平台级敏感明细（如未命中原生提问），仅 super_admin / admin。
 * 缺省（permission 未填）一律视为 public，向后兼容先前的字典条目。
 */
export type MetricPermission = 'public' | 'business' | 'confidential' | 'admin';

/** 各 permission 等级所需的最低访问档位（用于 canAccess 比较） */
export const PERMISSION_RANK: Record<MetricPermission, number> = {
  public: 0,
  business: 1,
  confidential: 2,
  admin: 3,
};

/** 各角色可访问的最高档位；未识别的角色视为普通业务用户（档位 1） */
export const ROLE_PERMISSION_RANK: Record<string, number> = {
  super_admin: 3,
  admin: 3,
  tenant_admin: 2,
  user: 1,
};

/**
 * 判断指定 permission 等级对某角色是否可见。
 * @param permission 指标的可见性等级（缺省视为 'public'，向后兼容）
 * @param role 当前用户角色（取自 useAuthStore.user.role）
 */
export function canAccess(permission?: string, role?: string | null): boolean {
  const required = PERMISSION_RANK[(permission as MetricPermission) ?? 'public'] ?? 0;
  const granted = ROLE_PERMISSION_RANK[role ?? ''] ?? 1;
  return granted >= required;
}

/**
 * 判断某个 metric_code 对当前角色是否可见（供看板 KPI/区块渲染判断）。
 * 指标未收录于字典时视为可见（公共），保证向后兼容。
 * @returns true=可见且应渲染；false=应隐藏（不渲染，而非显示空值）
 */
export function isMetricVisible(metricCode?: string | null, role?: string | null): boolean {
  if (!metricCode) return true;
  const entry = METRICS_REGISTRY[metricCode];
  if (!entry) return true;
  return canAccess(entry.permission, role);
}

export interface MetricRegistryEntry {
  /** 指标展示名 */
  name: string;
  /** 口径公式（与后端 analytics.py 实际计算一致） */
  formula: string;
  /** 唯一数据来源（接口 + 字段），跨 Tab 一致取此处 */
  data_source: string;
  /** 刷新窗口：随所选时间范围实时/按后端缓存重建 */
  refresh_window: string;
  /** 单位 */
  unit?: string;
  /** 同义别名词（业务上指向同一指标） */
  alias?: string[];
  /** tooltip 文案（KpiStatCard / StatisticTitle 从字典渲染，而非硬编码） */
  tip: string;
  /** 可见性等级（S9 预留） */
  permission?: string;
  /** 目标值（S3 目标达成率预留） */
  target?: number;
  /** S6 告警阈值默认值：低于该阈值（比率类 0-1）触发越阈（可被用户按租户覆盖） */
  alert_operator?: 'lt' | 'lte' | 'gt' | 'gte';
  alert_threshold?: number;
  alert_level?: 'warning' | 'critical';
  /** 口径版本 */
  version: number;
}

export const METRICS_REGISTRY: Record<string, MetricRegistryEntry> = {
  hit_rate: {
    name: '检索命中率',
    formula: '有引用来源（sources 非空）或数据库查询命中（data_result）的 assistant 消息数 / 全部 assistant 消息数',
    data_source: 'GET /analytics/overview → quality.hit_rate',
    refresh_window: '随所选时间范围实时（后端缓存 300s）',
    unit: '%',
    alias: ['coverage_rate', 'recall_rate'],
    tip: '命中 = 有文档来源或数据库查询命中（data_result）的 assistant 消息数 / 全部 assistant 消息数。recall_rate / coverage_rate 均为本指标别名，唯一主指标名为 hit_rate。分母为 0（无 assistant 消息）时显示 --。',
    permission: 'business',
    target: 0.8,
    alert_operator: 'lt',
    alert_threshold: 0.6,
    alert_level: 'warning',
    version: 1,
  },
  recall_rate: {
    name: '召回率（hit_rate 别名）',
    formula: '同主指标 hit_rate：有引用来源或数据库命中的 assistant 消息数 / 全部 assistant 消息数',
    data_source: 'GET /analytics/overview → quality.recall_rate（= hit_rate）',
    refresh_window: '随所选时间范围实时（后端缓存 300s）',
    unit: '%',
    alias: ['hit_rate'],
    tip: 'recall_rate 为检索命中率 hit_rate 的别名，请以唯一主指标 hit_rate 为准，避免跨 Tab 口径漂移。分母为 0 时显示 --。',
    version: 1,
  },
  coverage_rate: {
    name: '溯源覆盖率（hit_rate 别名）',
    formula: '同主指标 hit_rate：有引用来源或数据库命中的 assistant 消息数 / 全部 assistant 消息数',
    data_source: 'GET /analytics/overview → quality.coverage_rate（= hit_rate）',
    refresh_window: '随所选时间范围实时（后端缓存 300s）',
    unit: '%',
    alias: ['hit_rate'],
    tip: 'coverage_rate 为检索命中率 hit_rate 的别名，请以唯一主指标 hit_rate 为准。分母为 0 时显示 --。',
    version: 1,
  },
  satisfaction_rate: {
    name: '满意度',
    formula: '（评分≥4 或点赞）的反馈数 / 有反馈（ChatFeedback）的消息数',
    data_source: 'GET /analytics/overview → quality.satisfaction_rate（0-1）',
    refresh_window: '随所选时间范围实时（后端缓存 300s）',
    unit: '%',
    alias: ['satisfaction_score'],
    tip: '满意度 = 评分≥4 或点过赞的反馈数 / 有反馈的消息数（反馈样本内的满意占比）。无反馈样本（分母为 0）时显示 --。',
    permission: 'confidential',
    target: 0.8,
    alert_operator: 'lt',
    alert_threshold: 0.6,
    alert_level: 'warning',
    version: 1,
  },
  satisfaction_score: {
    name: '满意度（0-5 分制）',
    formula: '有评分（rating 非空）的反馈平均分（0-5 分制）',
    data_source: 'GET /analytics/overview → chat.avg_rating（后端 quality.satisfaction_score）',
    refresh_window: '随所选时间范围实时（后端缓存 300s）',
    unit: '/5.0',
    tip: '有评分反馈的平均分（0-5 分制）。无评分反馈样本时显示 --。',
    permission: 'confidential',
    target: 4,
    version: 1,
  },
  adoption_rate: {
    name: '回答采纳率',
    formula: '有帮助（is_helpful=true）的反馈数 / 总反馈数（同准确率 accuracy_rate）',
    data_source: 'GET /analytics/overview → quality.adoption_rate（= accuracy_rate）',
    refresh_window: '随所选时间范围实时（后端缓存 300s）',
    unit: '%',
    tip: '采纳率 = 有帮助反馈数 / 总反馈数（与准确率 accuracy_rate 相同）。无反馈样本（分母为 0）时显示 --。',
    permission: 'confidential',
    target: 0.8,
    alert_operator: 'lt',
    alert_threshold: 0.6,
    alert_level: 'warning',
    version: 1,
  },
  feedback_coverage: {
    name: '反馈覆盖率',
    formula: '有反馈（ChatFeedback）的 assistant 消息数 / 全部 assistant 消息数（评估样本充足度）',
    data_source: 'GET /analytics/overview → quality.feedback_coverage',
    refresh_window: '随所选时间范围实时（后端缓存 300s）',
    unit: '%',
    tip: '反馈覆盖率 = 有评分/反馈的 assistant 消息占比，衡量评估样本是否充足。分母为 0（无 assistant 消息）时显示 --。',
    alert_operator: 'lt',
    alert_threshold: 0.3,
    alert_level: 'warning',
    version: 1,
  },
  missed_count: {
    name: '未命中数',
    formula: '当前时间范围内未命中（无引用来源且无数据库命中）的 user 提问数',
    data_source: 'GET /analytics/chat/missed → items 数量（看板未命中 TOP 列表）',
    refresh_window: '随所选时间范围实时（后端缓存 300s）',
    unit: '条',
    tip: '未命中 = 有引用来源或数据库命中（data_result）之外的提问数；数量过高反映检索质量下降。无数据时显示 --。',
    permission: 'admin',
    alert_operator: 'gt',
    alert_threshold: 20,
    alert_level: 'warning',
    version: 1,
  },
  avg_generation_ms: {
    name: '平均生成耗时',
    formula: 'avg（assistant 消息的 latency_ms）—— 大模型生成/回复耗时段，非 HTTP 端到端响应',
    data_source: 'GET /analytics/overview → quality.avg_latency_ms',
    refresh_window: '随所选时间范围实时（后端缓存 300s）',
    unit: 'ms',
    tip: 'assistant 消息平均生成耗时（单位 ms），非 HTTP 端到端响应，切勿与 avg_latency_ms（HTTP 端到端）混用。无 assistant 消息时显示 --。',
    version: 1,
  },
  avg_latency_ms: {
    name: '平均HTTP响应耗时（端到端）',
    formula: 'HTTP 端到端平均响应耗时（含网络与排队，由运维侧采集）',
    data_source: '运维侧采集 / /ops/monitoring（区别于生成耗时段）',
    refresh_window: '随运维监控轮询刷新',
    unit: 'ms',
    tip: 'HTTP 端到端响应平均耗时，含网络与排队；与「平均生成耗时 avg_generation_ms」不同义，不要混用。',
    version: 1,
  },
  error_rate: {
    name: '错误率（5xx）',
    formula: '5xx 错误请求数 / 总请求数',
    data_source: '运维监控 /ops/monitoring（看板不重复计算）',
    refresh_window: '随运维监控轮询刷新',
    unit: '%',
    tip: '基础设施错误率由运维模块 /ops/monitoring 统一提供，看板不重复计算；请前往运维监控面板查看。',
    version: 1,
  },
  retention_rate: {
    name: '留存率（COHORT）',
    formula: '按用户首次出现日期（ChatSession.created_at 首见 cohort）归一，回访 D0/D1/D7/D30 的活跃去重用户占比',
    data_source: 'GET /analytics/users/retention → retention.days / retention.cohorts',
    refresh_window: '随所选时间范围实时（后端缓存 300s）',
    unit: '%',
    tip: '留存 = 基于聊天会话数据派生的用户留存（COHORT），与 ops 审计日志保留天数配置（/ops/audit/retention）语义截然不同，切勿混用。D1/D7/D30 仅对窗口内已回访满该天数的 cohort 计算，未满显示 --；样本过小标 low 亦显示 --，不渲染误导性 0。',
    permission: 'business',
    version: 1,
  },
  session_depth: {
    name: '会话深度分布',
    formula: '单会话内消息数分桶（1轮 / 2-5轮 / 6-10轮 / 10+轮）的会话量占比',
    data_source: 'GET /analytics/users/retention → session_depth',
    refresh_window: '随所选时间范围实时（后端缓存 300s）',
    unit: '%',
    tip: '会话深度 = 单会话内消息数分桶占比，反映对话交互深度。无会话数据时显示 --，不渲染误导性 0。',
    permission: 'business',
    version: 1,
  },
  funn_active_to_feedback: {
    name: '用户行为漏斗转化率（活跃→提问→反馈）',
    formula: '活跃用户（窗口内有消息）→ 提问用户（发送过 user 消息）→ 反馈用户（提交过反馈）的逐级转化率',
    data_source: 'GET /analytics/users/retention → funnel',
    refresh_window: '随所选时间范围实时（后端缓存 300s）',
    unit: '%',
    tip: '漏斗逐级转化 = 该段用户数 / 上一段用户数。活跃用户为 0 时整体渲染 --（不显示误导性 0%）。',
    permission: 'business',
    version: 1,
  },
};

/** 按 metric_code 取字典条目，未收录返回 undefined */
export function getMetric(metricCode?: string | null): MetricRegistryEntry | undefined {
  return metricCode ? METRICS_REGISTRY[metricCode] : undefined;
}

/** 依据质量标记与原始值判断是否应渲染 `--`（无数据/分母 0/样本过小均视为不可信） */
export function resolveQuality(
  value: number | null | undefined,
  quality?: MetricQuality,
): MetricQuality {
  if (quality === 'low' || quality === 'na') return quality;
  if (value == null || Number.isNaN(value as number)) return 'na';
  return 'ok';
}

/** 将数值解析为前端展示值；quality 为 low/na 或 value 缺失时返回 '--'（而非 0 或误导数值） */
export function resolveValue(
  value: number | null | undefined,
  quality?: MetricQuality,
): string | number {
  return resolveQuality(value, quality) === 'ok' ? (value as number) : '--';
}