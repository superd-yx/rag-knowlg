import dayjs from 'dayjs';
import utc from 'dayjs/plugin/utc';
import timezone from 'dayjs/plugin/timezone';

dayjs.extend(utc);
dayjs.extend(timezone);

// 北京时间目标时区
const TARGET_TZ = 'Asia/Shanghai';

/**
 * 把后端返回的 UTC ISO 字符串格式化为北京时间显示。
 * 兼容三种输入：
 * 1. 带 +00:00 后缀（方案 B 改造后）：dayjs.utc(v).tz(TARGET_TZ) 正确转北京
 * 2. 带 Z 后缀：同上
 * 3. 无时区后缀（旧数据兼容）：先按 UTC 解析再转北京
 */
export const fmtTime = (v?: string | null | Date, fmt = 'YYYY-MM-DD HH:mm:ss'): string => {
  if (!v) return '-';
  try {
    const d = dayjs.utc(v);
    if (!d.isValid()) return '-';
    return d.tz(TARGET_TZ).format(fmt);
  } catch {
    return dayjs(v).format(fmt);  // 兜底
  }
};

export const fmtDate = (v?: string | null | Date): string => fmtTime(v, 'YYYY-MM-DD');
export const fmtTimeOnly = (v?: string | null | Date): string => fmtTime(v, 'HH:mm:ss');
export const fmtDateTime = (v?: string | null | Date): string => fmtTime(v, 'YYYY-MM-DD HH:mm:ss');
export const fmtDateTimeFull = (v?: string | null | Date): string => fmtTime(v, 'YYYY-MM-DD HH:mm:ss.SSS');

// 用于 dayjs Dayjs 对象的转换（如 DatePicker 的 value）
export const toBeijingDayjs = (v?: string | null | Date): dayjs.Dayjs | null => {
  if (!v) return null;
  try {
    const d = dayjs.utc(v);
    return d.isValid() ? d.tz(TARGET_TZ) : null;
  } catch {
    return null;
  }
};

// 当前北京时间
export const nowBeijing = (): dayjs.Dayjs => dayjs.utc().tz(TARGET_TZ);
