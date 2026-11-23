import type { Item, Kind } from '../types';

export const KIND_LABEL: Record<Kind, string> = { tweet: '推特', exchange: '交易所', news: '新闻' };

export function ago(ts: number, nowMs: number = Date.now()): string {
  const s = Math.max(0, nowMs / 1000 - ts);
  if (s < 60) return Math.floor(s) + '秒前';
  if (s < 3600) return Math.floor(s / 60) + '分钟前';
  if (s < 86400) return Math.floor(s / 3600) + '小时前';
  const d = new Date(ts * 1000);
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

export const clock = (ts: number) => new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false });

export function parseKeywords(s: string): string[] {
  return s.split(/[,，\n]/).map((x) => x.trim()).filter(Boolean);
}

const reEsc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/** 关键词 + 搜索词合成一个正则，用于高亮。没有词时返回 null。 */
export function highlightRegex(words: string[]): RegExp | null {
  const w = words.filter(Boolean);
  return w.length ? new RegExp('(' + w.map(reEsc).join('|') + ')', 'gi') : null;
}

const haystack = (it: Item) => (it.text + ' ' + it.source + ' ' + (it.author || '')).toLowerCase();

export function matchesKeyword(it: Item, keywords: string[]): boolean {
  if (!keywords.length) return false;
  const hay = haystack(it);
  return keywords.some((k) => hay.includes(k.toLowerCase()));
}

export function passesFilter(it: Item, kind: Kind | '', q: string): boolean {
  if (kind && it.kind !== kind) return false;
  if (q && !haystack(it).includes(q.toLowerCase())) return false;
  return true;
}

export type ExchangeTag = { cls: 'list' | 'delist' | 'perp'; label: string } | null;

export function exchangeTag(it: Item): ExchangeTag {
  if (it.kind !== 'exchange') return null;
  const s = (it.source + ' ' + it.text).toLowerCase();
  if (/下架|delist|removal of spot|will remove/.test(s)) return { cls: 'delist', label: '下架' };
  if (/futures|perpetual|合约/.test(s)) return { cls: 'perp', label: '合约' };
  if (/新币上线|will list|listing|上线|new listings|launchpool|to list/.test(s)) return { cls: 'list', label: '上币' };
  return null;
}

export const sourceLabel = (n: string) =>
  n
    .replace(/^rss:/, '')
    .replace(/^twitter-accounts-/, '推特账号组 ')
    .replace(/^twitter-search-/, '推特搜索 ')
    .replace('binance-48', 'Binance 新币上线')
    .replace('binance-161', 'Binance 下架')
    .replace(/^okx$/, 'OKX 公告')
    .replace(/^bybit$/, 'Bybit 公告');
