import type { LiveState } from '../hooks/useLiveStream';

const LIVE_TEXT: Record<LiveState, string> = { connecting: '连接中', on: '实时', off: '已断开，重连中' };

/** 连接状态。role="status"：读屏会播报变化。 */
export function LiveBadge({ live }: { live: LiveState }) {
  return (
    <span className={'live ' + (live === 'connecting' ? '' : live)} role="status">
      <span className="dot" aria-hidden="true" />
      <span>{LIVE_TEXT[live]}</span>
    </span>
  );
}
