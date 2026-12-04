import type { Item, Kind, ResearchAction, ResearchSnapshot, Status } from './types';

export const PAGE_SIZE = 50;

// 所有网络请求集中在这里，组件里只调用函数，不关心 URL 怎么拼。
export async function fetchItems(
  opts: { kind: Kind | ''; q: string; before: number | null },
  signal?: AbortSignal,
): Promise<{ items: Item[]; today: Partial<Record<Kind, number>> }> {
  const params = new URLSearchParams({ limit: String(PAGE_SIZE) });
  if (opts.kind) params.set('kind', opts.kind);
  if (opts.q) params.set('q', opts.q);
  if (opts.before) params.set('before', String(opts.before));
  const r = await fetch('/api/items?' + params, { signal });
  if (!r.ok) throw new Error(`服务器返回 ${r.status}`);
  // 后端把列表和「今天各类型条数」放在同一次数据库读取里返回，
  // 这样标签上的数字和下面的列表一定对得上（不会出现「新闻 5」但列表里有 6 条）。
  const data = await r.json();
  return Array.isArray(data) ? { items: data, today: {} } : data;
}

export async function fetchStatus(): Promise<Status> {
  const r = await fetch('/api/status');
  if (!r.ok) throw new Error(`服务器返回 ${r.status}`);
  return r.json();
}

// ---------------------------------------------------------------- AI 研究员

export async function fetchResearch(signal?: AbortSignal): Promise<ResearchSnapshot> {
  const r = await fetch('/api/research/tasks', { signal });
  if (!r.ok) throw new Error(r.status === 503 ? 'AI 研究员未启用' : `服务器返回 ${r.status}`);
  return r.json();
}

/** POST 一个 JSON。失败时把服务端给的中文说明抛出来，界面直接显示。 */
async function post<T>(url: string, body: unknown): Promise<T> {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  let data: { message?: string; error?: string } & T;
  try {
    data = await r.json();
  } catch {
    throw new Error(`服务器返回 ${r.status}`);
  }
  if (!r.ok) throw new Error(data.message || data.error || `服务器返回 ${r.status}`);
  return data;
}

export const researchAction = (id: string, action: ResearchAction, extra: Record<string, unknown> = {}) =>
  post<{ ok: boolean; message: string }>(`/api/research/tasks/${id}/action`, { action, ...extra });

export const startResearch = (uid: string) => post<{ id: string; created: boolean }>('/api/research/tasks', { uid });

export const runScenario = (scenario: string) => post<{ ok: boolean }>('/api/research/demo', { scenario });
