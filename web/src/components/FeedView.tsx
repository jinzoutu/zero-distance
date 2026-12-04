import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { startResearch } from '../api';
import type { Research } from '../hooks/useResearch';
import { AlertPanel } from './AlertPanel';
import { Feed } from './Feed';
import { Header, type PanelName } from './Header';
import { SourcePanel } from './SourcePanel';
import { useDebounced } from '../hooks/useDebounced';
import { useFeed } from '../hooks/useFeed';
import { useLiveStream } from '../hooks/useLiveStream';
import { useStatus } from '../hooks/useStatus';
import { useStoredBool, useStoredString } from '../hooks/useStoredState';
import { beep, showNotification } from '../lib/alerts';
import { highlightRegex, matchesKeyword, parseKeywords, passesFilter } from '../lib/format';
import type { Item, Kind } from '../types';

const BASE_TITLE = document.title;

interface Props {
  nav: ReactNode;
  research: Research;
  navigate: (to: string) => void;
  toast: (msg: string) => void;
}

/** 资讯流视图（原来的 App）。新增：每张卡片可以发起 AI 研究，已在研究的显示状态。 */
export function FeedView({ nav, research, navigate, toast }: Props) {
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
  // 每次加载列表时后端顺带返回的计数更新、而且和列表是同一份快照，优先用它
  useEffect(() => {
    if (feed.today) setToday(feed.today);
  }, [feed.today]);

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

  // 对一条消息发起研究：已经研究过的直接跳过去（后端按消息去重）
  const onResearch = useCallback(
    async (uid: string) => {
      try {
        const r = await startResearch(uid);
        navigate(`#/research/${r.id}`);
      } catch (e) {
        toast(e instanceof Error ? e.message : String(e));
      }
    },
    [navigate, toast],
  );

  const srcSummary = status
    ? `${status.sources.filter((s) => s.last_ok && !s.error).length}/${status.sources.length}`
    : '数据源';

  return (
    <>
      <Header
        nav={nav}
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
          researchByItem={research.byItem}
          onResearch={research.info ? onResearch : undefined}
          onLoadMore={() => feed.load(false)}
          onRetry={() => feed.load(!feed.entries.length)}
        />
      </main>
    </>
  );
}
