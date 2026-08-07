import dayjs from 'dayjs';
import utc from 'dayjs/plugin/utc';
import timezone from 'dayjs/plugin/timezone';
import type { ChatSession } from '@/types';

dayjs.extend(utc);
dayjs.extend(timezone);

const TZ = 'Asia/Shanghai';

export type SessionBucket = '置顶' | '今天' | '昨天' | '7天内' | '更早';

const BUCKET_ORDER: SessionBucket[] = ['置顶', '今天', '昨天', '7天内', '更早'];

/** 把后端 UTC ISO 时间转为北京时间 Dayjs */
const toBeijing = (v: string): dayjs.Dayjs | null => {
  try {
    const d = dayjs.utc(v).tz(TZ);
    return d.isValid() ? d : null;
  } catch {
    return null;
  }
};

/** 按 updated_at 计算会话所属时间分组（北京时间） */
export function getSessionBucket(updatedAt: string | null | undefined, now: dayjs.Dayjs = dayjs().tz(TZ)): Exclude<SessionBucket, '置顶'> {
  const d = updatedAt ? toBeijing(updatedAt) : null;
  if (!d) return '更早';
  if (d.isSame(now, 'day')) return '今天';
  if (d.isSame(now.subtract(1, 'day'), 'day')) return '昨天';
  if (d.isAfter(now.subtract(7, 'day'))) return '7天内';
  return '更早';
}

/**
 * 分组结果：置顶组优先，其后按 今天 → 昨天 → 7天内 → 更早 有序排列，空组省略。
 * pinnedIds 中的会话进入「置顶」组，不再出现在时间分组。
 */
export function groupSessionsByBucket(
  sessions: ChatSession[],
  pinnedIds: string[] = [],
  now: dayjs.Dayjs = dayjs().tz(TZ),
): { bucket: SessionBucket; items: ChatSession[] }[] {
  const pinnedSet = new Set(pinnedIds);
  const groups = BUCKET_ORDER.map((bucket) => {
    if (bucket === '置顶') {
      return { bucket, items: sessions.filter((s) => pinnedSet.has(s.id)) };
    }
    return {
      bucket,
      items: sessions.filter((s) => !pinnedSet.has(s.id) && getSessionBucket(s.updated_at, now) === bucket),
    };
  });
  return groups.filter((g) => g.items.length > 0);
}

/** 会话条目副行时间展示：今天→HH:mm；昨天→昨天 HH:mm；7天内→MM-DD；更早→YYYY-MM-DD */
export function formatSessionTime(updatedAt: string | null | undefined, now: dayjs.Dayjs = dayjs().tz(TZ)): string {
  const d = updatedAt ? toBeijing(updatedAt) : null;
  if (!d) return '-';
  if (d.isSame(now, 'day')) return d.format('HH:mm');
  if (d.isSame(now.subtract(1, 'day'), 'day')) return `昨天 ${d.format('HH:mm')}`;
  if (d.isAfter(now.subtract(7, 'day'))) return d.format('MM-DD');
  return d.format('YYYY-MM-DD');
}
