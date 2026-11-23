import { useCallback, useSyncExternalStore } from 'react';

/**
 * 极简路由：#/ 是资讯流，#/research 是任务列表，#/research/<id> 是某个任务。
 * 用 hash 而不是 history API：Python 后端只托管一个 index.html，不需要为每个路径配置回退。
 */
export type Route = { view: 'feed' } | { view: 'research'; taskId: string | null };

function parse(hash: string): Route {
  const m = hash.match(/^#\/research(?:\/([\w-]+))?/);
  return m ? { view: 'research', taskId: m[1] ?? null } : { view: 'feed' };
}

const subscribe = (cb: () => void) => {
  window.addEventListener('hashchange', cb);
  return () => window.removeEventListener('hashchange', cb);
};

export function useHashRoute() {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash);
  const navigate = useCallback((to: string) => {
    if (window.location.hash !== to) window.location.hash = to;
  }, []);
  return { route: parse(hash), navigate };
}
