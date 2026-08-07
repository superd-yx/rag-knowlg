/**
 * chat 模块语义色常量 —— 集中管理，禁止在组件中散写 hex。
 * 亮蓝色系 #1677ff（与全局 antd 主色、知识管理菜单选中色保持一致，全模块风格统一）；
 * 危险红 #FF4040、浅灰侧栏、三级文本色。
 */
export const CHAT_THEME = {
  /** 品牌主色（亮蓝，与全局 colorPrimary 一致） */
  primary: '#1677ff',
  primaryHover: '#4096ff',
  primaryActive: '#0958d9',
  /** 主色浅底（选中条目 / hover 卡片底） */
  primaryWeak: '#E6F4FF',
  /** 主色弱描边（chip 边框） */
  primaryBorder: '#91CAFF',
  /** 参考来源 chip 底色 */
  sourceChipBg: '#E6F4FF',
  /** 危险红：删除 / 停止 / 危险确认 / 点踩激活 */
  danger: '#FF4040',
  dangerHover: '#E63B3B',
  dangerWeak: '#FEF0F0',
  /** 会话侧栏 */
  sidebarBg: '#F5F6F8',
  sidebarWidth: 300,
  sidebarBorder: '#E6EBF1',
  surfaceHover: '#EBEFF4',
  /** 气泡 */
  bubbleUserBg: '#1677ff',
  bubbleAssistantBg: '#FFFFFF',
  bubbleBorder: '#E6EBF1',
  /** 分隔线 / 日期分隔条 */
  divider: '#EFF2F5',
  /** 三级文本 */
  textPrimary: '#1F2329',
  textSecondary: '#66707A',
  textTertiary: '#9AA4AF',
} as const;

/** antd 局部覆盖 token（嵌套 ConfigProvider 使用，仅包 chat 页面内容，不碰全局菜单） */
export const CHAT_ANTD_TOKEN = {
  colorPrimary: CHAT_THEME.primary,
  colorError: CHAT_THEME.danger,
  borderRadius: 8,
} as const;
