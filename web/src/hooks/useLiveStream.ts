import { useEffect, useState } from 'react';
import type { Item } from '../types';
import { useLatest } from './useLatest';

export type LiveState = 'connecting' | 'on' | 'off';

/**
 * 订阅 /api/stream（Server-Sent Events）。
 * - 浏览器的 EventSource 自己会按服务端的 retry: 3000 重连；
 *   只有它彻底放弃（CLOSED）时，我们 5 秒后手动新建一个。
 * - 断线后再连上时调用 onReconnect，让页面重新拉一次历史，补上断线期间漏掉的消息。
 * - 服务端发现这个页面处理不过来（队列堆满）时，会先发一个 `gap` 事件再断开。
 *   我们立刻重连并重拉历史：漏掉的消息都在数据库里，不会丢。
 */
export function useLiveStream(onItem: (it: Item) => void, onReconnect: () => void): LiveState {
  const [state, setState] = useState<LiveState>('connecting');
  const onItemRef = useLatest(onItem);
  const onReconnectRef = useLatest(onReconnect);

  useEffect(() => {
    let es: EventSource | null = null;
    let retryTimer: ReturnType<typeof setTimeout> | undefined;
    let wasOff = false;
    let disposed = false;

    function connect() {
      clearTimeout(retryTimer);
      es = new EventSource('/api/stream');
      es.onopen = () => {
        setState('on');
        if (wasOff) onReconnectRef.current();
        wasOff = false;
      };
      es.onmessage = (ev) => {
        try {
          onItemRef.current(JSON.parse(ev.data));
        } catch (e) {
          console.error(e);
        }
      };
      es.addEventListener('gap', () => {
        es?.close();
        setState('off');
        wasOff = true;
        retryTimer = setTimeout(connect, 500);
      });
      es.onerror = () => {
        setState('off');
        wasOff = true;
        if (es?.readyState === EventSource.CLOSED && !disposed) retryTimer = setTimeout(connect, 5000);
      };
    }
    connect();

    // 清理函数：组件卸载时关掉连接。开发模式下 React 会故意挂载两次来帮你发现漏写清理的 bug。
    return () => {
      disposed = true;
      clearTimeout(retryTimer);
      es?.close();
    };
  }, [onItemRef, onReconnectRef]);

  return state;
}
