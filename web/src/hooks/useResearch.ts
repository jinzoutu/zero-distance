import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';
import { fetchResearch } from '../api';
import type { ResearchInfo, Scenario, Task } from '../types';
import type { LiveState } from './useLiveStream';
import { useLatest } from './useLatest';

/**
 * AI 研究员的数据层：「快照 + 增量」。
 *
 * 1. GET /api/research/tasks 拿全量快照和事件序号 seq
 * 2. 用 ?since=seq 订阅事件流：
 *    - task  事件：某个任务的完整快照，直接整份替换
 *    - delta 事件：流式文本片段，带 at（在全文中的起始位置），只有本地长度刚好等于 at 时才追加
 *    - reset 事件：服务端的补发缓冲区已经覆盖了我们断线期间的事件 → 重新拉快照
 * 3. 断线时浏览器自动带 Last-Event-ID 重连，服务端补发漏掉的事件
 *
 * 为什么 delta 要带 at？重连补发、或者快照和增量交错到达时，同一段文字可能收到两次。
 * 用位置判断能保证「追加」这个操作是幂等的：重复的直接忽略，下一份快照会纠正一切。
 */

interface State {
  tasks: Record<string, Task>;
  info: ResearchInfo | null;
  scenarios: Scenario[];
  error: string;
  skew: number; // 服务器时间 - 本机时间（秒）。倒计时要用服务器的时钟算
}

type Action =
  | { type: 'snapshot'; tasks: Task[]; info: ResearchInfo; scenarios: Scenario[]; skew: number }
  | { type: 'task'; task: Task }
  | { type: 'delta'; task: string; step: string; at: number; text: string }
  | { type: 'error'; error: string };

export function reducer(s: State, a: Action): State {
  switch (a.type) {
    case 'snapshot':
      return {
        tasks: Object.fromEntries(a.tasks.map((t) => [t.id, t])),
        info: a.info,
        scenarios: a.scenarios,
        error: '',
        skew: a.skew,
      };
    case 'task': {
      const old = s.tasks[a.task.id];
      if (old && old.rev > a.task.rev) return s; // 迟到的旧快照
      return { ...s, tasks: { ...s.tasks, [a.task.id]: a.task } };
    }
    case 'delta': {
      const t = s.tasks[a.task];
      if (!t) return s;
      const i = t.steps.findIndex((st) => st.id === a.step);
      if (i < 0 || t.steps[i].text.length !== a.at) return s; // 重复或乱序：忽略
      const steps = t.steps.slice();
      steps[i] = { ...steps[i], text: steps[i].text + a.text };
      return { ...s, tasks: { ...s.tasks, [t.id]: { ...t, steps } } };
    }
    case 'error':
      return { ...s, error: a.error };
  }
}

export type Transition = (prev: Task | undefined, next: Task) => void;

export function useResearch(onTransition?: Transition) {
  const [state, dispatch] = useReducer(reducer, { tasks: {}, info: null, scenarios: [], error: '', skew: 0 });
  const [conn, setConn] = useState<LiveState>('connecting');
  const [loaded, setLoaded] = useState(false);
  const tasksRef = useLatest(state.tasks);
  const onTransitionRef = useLatest(onTransition);
  const reloadRef = useRef<() => void>(() => {});

  useEffect(() => {
    let es: EventSource | null = null;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let disposed = false;
    let ctrl: AbortController | null = null;

    async function boot() {
      clearTimeout(timer);
      es?.close();
      ctrl?.abort();
      ctrl = new AbortController();
      try {
        const snap = await fetchResearch(ctrl.signal);
        if (disposed) return;
        dispatch({ type: 'snapshot', tasks: snap.tasks, info: snap.info, scenarios: snap.scenarios, skew: snap.now - Date.now() / 1000 });
        setLoaded(true);
        listen(snap.seq);
      } catch (e) {
        if (disposed || (e instanceof DOMException && e.name === 'AbortError')) return;
        dispatch({ type: 'error', error: e instanceof Error ? e.message : String(e) });
        setConn('off');
        timer = setTimeout(boot, 5000);
      }
    }

    function listen(since: number) {
      es = new EventSource(`/api/research/stream?since=${since}`);
      es.onopen = () => setConn('on');
      es.addEventListener('task', (ev) => {
        const task: Task = JSON.parse((ev as MessageEvent).data);
        const prev = tasksRef.current[task.id];
        if (!prev || prev.status !== task.status) onTransitionRef.current?.(prev, task);
        dispatch({ type: 'task', task });
      });
      es.addEventListener('delta', (ev) => {
        dispatch({ type: 'delta', ...JSON.parse((ev as MessageEvent).data) });
      });
      es.addEventListener('reset', () => boot());
      es.onerror = () => {
        setConn('off');
        // CONNECTING：浏览器自己会带 Last-Event-ID 重连；CLOSED：彻底放弃了，我们从快照重来
        if (es?.readyState === EventSource.CLOSED && !disposed) timer = setTimeout(boot, 5000);
      };
    }

    reloadRef.current = boot;
    boot();
    return () => {
      disposed = true;
      clearTimeout(timer);
      ctrl?.abort();
      es?.close();
    };
  }, [tasksRef, onTransitionRef]);

  const list = useMemo(() => Object.values(state.tasks).sort((a, b) => b.created - a.created), [state.tasks]);
  const byItem = useMemo(() => {
    const m: Record<string, Task> = {};
    for (const t of list) if (t.status !== 'cancelled' && !m[t.item.uid]) m[t.item.uid] = t;
    return m;
  }, [list]);
  const reload = useCallback(() => reloadRef.current(), []);

  return { ...state, list, byItem, conn, loaded, reload };
}

export type Research = ReturnType<typeof useResearch>;
