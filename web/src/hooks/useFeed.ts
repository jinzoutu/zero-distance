import { useCallback, useEffect, useLayoutEffect, useReducer, useRef, useState, type RefObject } from 'react';
import { fetchItems, PAGE_SIZE } from '../api';
import type { Item, Kind } from '../types';
import { useLatest } from './useLatest';

/** 列表里的一条：live = 是实时推来的（卡片会闪一下绿色）。 */
export interface Entry {
  item: Item;
  live: boolean;
}

interface FeedState {
  entries: Entry[];
  loading: boolean;
  done: boolean; // 历史已经翻到底
  error: string; // 最近一次加载失败的原因，空字符串表示没出错
}

type Action =
  | { type: 'reset' }
  | { type: 'loadStart' }
  | { type: 'loaded'; rows: Item[] }
  | { type: 'failed'; error: string }
  | { type: 'live'; item: Item };

// reducer：所有"列表怎么变"的规则集中在一个纯函数里。
// 输入旧状态 + 一个动作，返回新状态；不改旧对象（不可变更新），React 才能发现变化。
function reducer(s: FeedState, a: Action): FeedState {
  switch (a.type) {
    case 'reset':
      return { entries: [], loading: true, done: false, error: '' };
    case 'loadStart':
      return { ...s, loading: true, error: '' };
    case 'loaded': {
      const seen = new Set(s.entries.map((e) => e.item.uid));
      const fresh = a.rows.filter((r) => !seen.has(r.uid)).map((item) => ({ item, live: false }));
      return { entries: [...s.entries, ...fresh], loading: false, done: a.rows.length < PAGE_SIZE, error: '' };
    }
    case 'failed':
      return { ...s, loading: false, error: a.error };
    case 'live': {
      if (s.entries.some((e) => e.item.uid === a.item.uid)) return s;
      // 保持"新的在上"：插到第一条比它旧的前面
      let i = 0;
      while (i < s.entries.length && s.entries[i].item.published > a.item.published) i++;
      const entries = [...s.entries.slice(0, i), { item: a.item, live: true }, ...s.entries.slice(i)];
      return { ...s, entries };
    }
  }
}

const initial: FeedState = { entries: [], loading: true, done: false, error: '' };

/**
 * 资讯列表的全部逻辑：拉历史、翻页、插入实时消息、阅读时不被顶走。
 * 组件只管"长什么样"，这个 hook 管"数据怎么来、怎么变"。
 */
export function useFeed(kind: Kind | '', q: string, feedRef: RefObject<HTMLElement | null>) {
  const [state, dispatch] = useReducer(reducer, initial);
  const stateRef = useLatest(state);
  const abortRef = useRef<AbortController | null>(null);
  const [unseenAbove, setUnseenAbove] = useState(0);
  const [today, setToday] = useState<Partial<Record<Kind, number>> | null>(null);

  const load = useCallback(
    async (reset: boolean) => {
      // 翻页时如果正在加载或已经到底，就不重复请求；
      // 切换筛选（reset）时直接中止旧请求，避免旧结果回来覆盖新结果。
      if (!reset && (abortRef.current || stateRef.current.done)) return;
      abortRef.current?.abort();
      const ac = new AbortController();
      abortRef.current = ac;
      const entries = stateRef.current.entries;
      const before = reset || !entries.length ? null : entries[entries.length - 1].item.published;
      if (reset) {
        dispatch({ type: 'reset' });
        setUnseenAbove(0);
      } else dispatch({ type: 'loadStart' });
      try {
        const res = await fetchItems({ kind, q, before }, ac.signal);
        if (!ac.signal.aborted) {
          dispatch({ type: 'loaded', rows: res.items });
          setToday(res.today);
        }
      } catch (e) {
        if (!ac.signal.aborted) dispatch({ type: 'failed', error: e instanceof Error ? e.message : String(e) });
      } finally {
        if (abortRef.current === ac) abortRef.current = null;
      }
    },
    [kind, q, stateRef],
  );

  // 筛选条件变了（包括第一次渲染）就从头加载
  useEffect(() => {
    load(true);
  }, [load]);

  // ---- 实时插入 + 阅读位置保护 ----
  // 思路：插入前记下"用户正在看的那张卡"离视口顶部多远，插入后量一次，差多少就滚多少。
  // 为什么不直接"滚动新卡片的高度"？Chrome/Firefox 自带滚动锚定（overflow-anchor），
  // 有时已经替你补偿过了，再滚一次就会多滚一张卡（旧版页面在 Chrome 里就有这个问题）。
  // 量"差值"的做法不管浏览器有没有补偿过都对：已经补偿过，差值就是 0。
  const anchorRef = useRef<{ uid: string; top: number } | null>(null);
  const pendingRef = useRef<string[]>([]);

  const insertLive = useCallback(
    (item: Item) => {
      if (stateRef.current.entries.some((e) => e.item.uid === item.uid)) return;
      if (window.scrollY > 140 && !anchorRef.current) {
        // 正在往下看：找视口里第一张卡作为锚点
        const cards = feedRef.current?.querySelectorAll<HTMLElement>('.card') ?? [];
        for (const el of cards) {
          const top = el.getBoundingClientRect().top;
          if (top >= 0) {
            anchorRef.current = { uid: el.dataset.uid!, top };
            break;
          }
        }
      }
      pendingRef.current.push(item.uid);
      dispatch({ type: 'live', item });
    },
    [stateRef, feedRef],
  );

  // useLayoutEffect 在 DOM 更新之后、浏览器画到屏幕之前执行。
  // 在这一刻修正滚动位置，用户就看不到"被顶走再跳回来"的闪烁；换成 useEffect 会先画出错位的一帧。
  useLayoutEffect(() => {
    const pending = pendingRef.current;
    const anchor = anchorRef.current;
    pendingRef.current = [];
    anchorRef.current = null;
    if (!pending.length || !anchor) return;
    const find = (uid: string) => feedRef.current?.querySelector<HTMLElement>(`[data-uid="${CSS.escape(uid)}"]`);
    const el = find(anchor.uid);
    if (el) {
      const delta = el.getBoundingClientRect().top - anchor.top;
      if (Math.abs(delta) > 0.5) window.scrollBy(0, delta);
    }
    // 落在视口上方、用户没看到的新消息，计入"↑ N 条新消息"
    const above = pending.filter((uid) => {
      const n = find(uid);
      return n && n.getBoundingClientRect().bottom <= 0;
    }).length;
    if (above) setUnseenAbove((n) => n + above);
  }, [state.entries, feedRef]);

  // 滚回顶部附近就收起"↑ N 条新消息"
  useEffect(() => {
    if (!unseenAbove) return;
    const onScroll = () => {
      if (window.scrollY < 60) setUnseenAbove(0);
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => window.removeEventListener('scroll', onScroll);
  }, [unseenAbove]);

  return { ...state, today, load, insertLive, unseenAbove, clearUnseen: () => setUnseenAbove(0) };
}
