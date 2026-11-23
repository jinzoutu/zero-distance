import { useRef, type ReactNode } from 'react';
import type { LiveState } from '../hooks/useLiveStream';
import type { Kind } from '../types';
import { LiveBadge } from './LiveBadge';

export type PanelName = 'alert' | 'src' | null;

const TABS: { kind: Kind | ''; label: string }[] = [
  { kind: '', label: '全部' },
  { kind: 'tweet', label: '推特' },
  { kind: 'exchange', label: '交易所' },
  { kind: 'news', label: '新闻' },
];


interface Props {
  nav: ReactNode;
  live: LiveState;
  openPanel: PanelName;
  onTogglePanel: (p: Exclude<PanelName, null>) => void;
  srcSummary: string;
  kind: Kind | '';
  onKind: (k: Kind | '') => void;
  counts: Partial<Record<Kind, number>>;
  query: string;
  onQuery: (q: string) => void;
}

// 这是一个"受控"组件：自己不存状态，显示什么完全由 props 决定，用户操作通过回调告诉父组件。
export function Header({ nav, live, openPanel, onTogglePanel, srcSummary, kind, onKind, counts, query, onQuery }: Props) {
  const inputRef = useRef<HTMLInputElement>(null);
  const total = Object.values(counts).reduce((a, b) => a + (b || 0), 0);

  return (
    <header>
      <div className="wrap">
        <div className="bar">
          {nav}
          <LiveBadge live={live} />
          <div className="spacer" />
          <button
            className={'iconbtn' + (openPanel === 'alert' ? ' active' : '')}
            title="提醒设置"
            aria-label="提醒设置"
            aria-expanded={openPanel === 'alert'}
            aria-controls="alertPanel"
            onClick={() => onTogglePanel('alert')}
          >
            🔔 <span className="hide-sm">提醒</span>
          </button>
          <button
            className={'iconbtn' + (openPanel === 'src' ? ' active' : '')}
            title="数据源状态"
            aria-label={`数据源状态 ${srcSummary}`}
            aria-expanded={openPanel === 'src'}
            aria-controls="srcPanel"
            onClick={() => onTogglePanel('src')}
          >
            📡 <span>{srcSummary}</span>
          </button>
        </div>
        <div className="filters">
          <div className="tabs" role="tablist" aria-label="消息类型">
            {TABS.map((t) => {
              const n = t.kind ? counts[t.kind] : total;
              return (
                <button
                  key={t.kind}
                  role="tab"
                  aria-selected={kind === t.kind}
                  className={'tab' + (kind === t.kind ? ' on' : '')}
                  onClick={() => onKind(t.kind)}
                >
                  {t.label}
                  <span className="n" title="今日">
                    {n || ''}
                  </span>
                </button>
              );
            })}
          </div>
          <div className="search">
            <input
              ref={inputRef}
              type="search"
              placeholder="搜索：币种、关键词、账号…"
              aria-label="搜索"
              autoComplete="off"
              value={query}
              onChange={(e) => onQuery(e.target.value)}
            />
            {query && (
              <button
                className="clear"
                aria-label="清除"
                onClick={() => {
                  onQuery('');
                  inputRef.current?.focus();
                }}
              >
                ×
              </button>
            )}
          </div>
        </div>
      </div>
    </header>
  );
}
