import type { Item, Kind, Status } from './types';

export const PAGE_SIZE = 50;

// 所有网络请求集中在这里，组件里只调用函数，不关心 URL 怎么拼。
export async function fetchItems(
  opts: { kind: Kind | ''; q: string; before: number | null },
  signal?: AbortSignal,
): Promise<Item[]> {
  const params = new URLSearchParams({ limit: String(PAGE_SIZE) });
  if (opts.kind) params.set('kind', opts.kind);
  if (opts.q) params.set('q', opts.q);
  if (opts.before) params.set('before', String(opts.before));
  const r = await fetch('/api/items?' + params, { signal });
  if (!r.ok) throw new Error(`服务器返回 ${r.status}`);
  return r.json();
}

export async function fetchStatus(): Promise<Status> {
  const r = await fetch('/api/status');
  if (!r.ok) throw new Error(`服务器返回 ${r.status}`);
  return r.json();
}
