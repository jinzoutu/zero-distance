import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertPanel } from './components/AlertPanel';
import { Feed } from './components/Feed';
import { Header, type PanelName } from './components/Header';
import { SourcePanel } from './components/SourcePanel';
import { useDebounced } from './hooks/useDebounced';
import { useFeed } from './hooks/useFeed';
import { useLiveStream } from './hooks/useLiveStream';
import { useStatus } from './hooks/useStatus';
import { useStoredBool, useStoredString } from './hooks/useStoredState';
import { beep, showNotification } from './lib/alerts';
import { highlightRegex, matchesKeyword, parseKeywords, passesFilter } from './lib/format';
import type { Item, Kind } from './types';

const BASE_TITLE = document.title;

export function App() {
  // ---- 筛选 ----
  const [kind, setKind] = useState<Kind | ''>('');
  const [queryInput, setQueryInput] = useState('');
  const debouncedQuery = useDebounced(queryInput.trim(), 350);
  const q = queryInput.trim() ? debouncedQuery : ''; // 点 × 清空时立即生效，不等防抖

  // ---- 提醒设置（存在浏览器里） ----
  const [kwText, setKwText] = useStoredString('kw', '');
  const kwDebounced = useDebounced(kwText, 300);
  // useMemo：只有关键词文字变了才重新解析，否则沿用上次的数组（引用不变，Card 的 memo 才有效）
  const keywords = useMemo(() => parseKeywords(kwDebounced), [kwDebounced]);
  const highlight = useMemo(() => highlightRegex([...keywords, q]), [keywords, q]);
  const [sound, setSound] = useStoredBool('sound', true);
  const [exchangeAlert, setExchangeAlert] = useStoredBool('exAlert', true);
  const [notify, setNotify] = useStoredBool('notify', false);

  // ---- 数据 ----
  const feedRef = useRef<HTMLDivElement>(null);
  const feed = useFeed(kind, q, feedRef);
  const { status, error: statusError, refresh: refreshStatus } = useStatus();
  const [today, setToday] = useState<Partial<Record<Kind, number>>>({});
  useEffect(() => {
    if (status) setToday(status.today || {});
  }, [status]);

  // ---- 后台标签页的未读数：(3) 资讯流 ----
  const unreadRef = useRef(0);
  useEffect(() => {
    const onVis = () => {
      if (!document.hidden) {
        unreadRef.current = 0;
        document.title = BASE_TITLE;
      }
    };
    document.addEventListener('visibilitychange', onVis);
    return () => document.removeEventListener('visibilitychange', onVis);
  }, []);

  // ---- 实时消息到达时做的事 ----
  const seenLive = useRef(new Set<string>());
  const onItem = (it: Item) => {
    if (seenLive.current.has(it.uid)) return;
    seenLive.current.add(it.uid);
    setToday((t) => ({ ...t, [it.kind]: (t[it.kind] || 0) + 1 }));
    const hit = matchesKeyword(it, keywords);
    if (hit || (exchangeAlert && it.kind === 'exchange')) {
      if (sound) beep(it.kind === 'exchange');
      if (notify) showNotification(it, hit);
    }
    if (document.hidden) {
      unreadRef.current++;
      document.title = `(${unreadRef.current}) ${BASE_TITLE}`;
    }
    if (passesFilter(it, kind, q)) feed.insertLive(it);
  };
  const live = useLiveStream(onItem, () => feed.load(true));

  // ---- 面板 ----
  const [openPanel, setOpenPanel] = useState<PanelName>(null);
  const togglePanel = useCallback(
    (p: Exclude<PanelName, null>) => {
      setOpenPanel((cur) => (cur === p ? null : p));
      if (p === 'src' && openPanel !== 'src') refreshStatus();
    },
    [openPanel, refreshStatus],
  );

  const srcSummary = status
    ? `${status.sources.filter((s) => s.last_ok && !s.error).length}/${status.sources.length}`
    : '数据源';

  return (
    <>
      <Header
        live={live}
        openPanel={openPanel}
        onTogglePanel={togglePanel}
        srcSummary={srcSummary}
        kind={kind}
        onKind={setKind}
        counts={today}
        query={queryInput}
        onQuery={setQueryInput}
      />

      <div className="wrap">
        {openPanel === 'alert' && (
          <AlertPanel
            keywordsText={kwText}
            onKeywordsText={setKwText}
            sound={sound}
            onSound={(v) => {
              setSound(v);
              if (v) beep(false); // 打开时响一声，顺便让浏览器解锁音频
            }}
            exchangeAlert={exchangeAlert}
            onExchangeAlert={setExchangeAlert}
            notify={notify}
            onNotify={setNotify}
          />
        )}
        {openPanel === 'src' && <SourcePanel status={status} error={statusError} />}
      </div>

      {feed.unseenAbove > 0 && (
        <button
          className="newpill"
          onClick={() => {
            window.scrollTo({ top: 0, behavior: 'smooth' });
            feed.clearUnseen();
          }}
        >
          ↑ {feed.unseenAbove} 条新消息
        </button>
      )}

      <main className="wrap">
        <Feed
          feedRef={feedRef}
          entries={feed.entries}
          loading={feed.loading}
          done={feed.done}
          error={feed.error}
          filtered={!!(kind || q)}
          keywords={keywords}
          highlight={highlight}
          onLoadMore={() => feed.load(false)}
          onRetry={() => feed.load(!feed.entries.length)}
        />
      </main>
    </>
  );
}
