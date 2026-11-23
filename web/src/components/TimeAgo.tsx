import { useNow } from '../hooks/useNow';
import { ago, clock } from '../lib/format';

/** "3分钟前"，每 5 秒自动更新；5 分钟内的显示为绿色。 */
export function TimeAgo({ ts }: { ts: number }) {
  const now = useNow();
  const fresh = now / 1000 - ts < 300;
  return (
    <time className={'time' + (fresh ? ' fresh' : '')} dateTime={new Date(ts * 1000).toISOString()} title={clock(ts)}>
      {ago(ts, now)}
    </time>
  );
}
