/**
 * chat 模块语义色常量 —— 集中管理，禁止在组件中散写 hex。
 * 对齐 v2 设计系统（design-system.css）：
 * - 主色：深墨蓝 #2D3B5E（对应 --accent-primary）
 * - 危险红：#B91C1C（对应 --status-error）
 * - 三级文本、边框、分隔线均对齐 design-system.css
 *
 * 所有颜色改为设计 token 引用（var(--x, fallback)），浅色取 fallback，
 * 深色模式（[data-theme="dark"]）下自动取 globals.css 中的 dark token，
 * 修复会话历史/气泡/输入框等局部深色不生效问题。
 * 注意：CHAT_ANTD_TOKEN 供 antd ConfigProvider 计算用，必须保持真实 hex。
 */
export const CHAT_THEME = {
  /** 品牌主色（墨蓝，对齐 --accent-primary） */
  primary: 'var(--accent-primary, #2D3B5E)',
  primaryHover: 'var(--accent-primary-hover, #3D4C77)',
  primaryActive: 'var(--accent-primary-active, #222C48)',
  /** 主色浅底（选中条目 / hover 卡片底，对应 --accent-primary-soft） */
  primaryWeak: 'var(--accent-primary-soft, #E8EAF0)',
  /** 主色弱描边（chip 边框，对应 --accent-primary-border） */
  primaryBorder: 'var(--accent-primary-border, #C5CAD8)',
  /** 参考来源 chip 底色（对应 --accent-primary-soft） */
  sourceChipBg: 'var(--accent-primary-soft, #E8EAF0)',
  /** 危险红（对应 --status-error） */
  danger: 'var(--status-error, #B91C1C)',
  dangerHover: 'var(--status-error, #A01919)',
  dangerWeak: 'var(--status-error-bg, #FBECEC)',
  /** 会话侧栏（对应 --bg-surface / --border-default） */
  sidebarBg: 'var(--bg-surface, #FFFFFF)',
  sidebarWidth: 280,
  sidebarBorder: 'var(--border-default, #E8E6E1)',
  surfaceHover: 'var(--bg-hover, #F0EFEB)',
  /** 气泡（user=主色墨蓝，assistant=表面色+细边框） */
  bubbleUserBg: 'var(--accent-primary, #2D3B5E)',
  bubbleAssistantBg: 'var(--bg-elevated, #FFFFFF)',
  bubbleBorder: 'var(--border-default, #E8E6E1)',
  /** 分隔线 / 日期分隔条 */
  divider: 'var(--border-subtle, #F0EEE9)',
  /** 三级文本（对应 --text-primary/secondary/tertiary） */
  textPrimary: 'var(--text-primary, #1A1A2E)',
  textSecondary: 'var(--text-secondary, #5A5A6E)',
  textTertiary: 'var(--text-tertiary, #8E8E9E)',
  textInverse: 'var(--accent-on-primary, #FFFFFF)',
} as const;

/** antd 局部覆盖 token（嵌套 ConfigProvider 使用，仅包 chat 页面内容，不碰全局菜单）。
 *  注意：antd token 需真实色值参与计算，不能使用 CSS 变量。 */
export const CHAT_ANTD_TOKEN = {
  colorPrimary: '#2D3B5E',
  colorError: '#B91C1C',
  borderRadius: 8,
} as const;
