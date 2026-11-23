import { useSyncExternalStore } from 'react';

// 全页面共享一个"时钟"，每 5 秒跳一次。
// 每张卡片的"3分钟前"都订阅它，只有时间文字会重新渲染，卡片其他部分不动。
// useSyncExternalStore 是 React 官方用来订阅"React 外部的数据源"的 hook。

const TICK_MS = 5000;
let now = Date.now();
const listeners = new Set<() => void>();
let timer: ReturnType<typeof setInterval> | undefined;

function subscribe(cb: () => void) {
  listeners.add(cb);
  if (!timer) {
    timer = setInterval(() => {
      now = Date.now();
      listeners.forEach((l) => l());
    }, TICK_MS);
  }
  return () => {
    listeners.delete(cb);
    if (!listeners.size) {
      clearInterval(timer);
      timer = undefined;
    }
  };
}

export function useNow(): number {
  return useSyncExternalStore(subscribe, () => now);
}
