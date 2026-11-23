import { useEffect, useRef, type RefObject } from 'react';
import type { Entry } from '../hooks/useFeed';
import { useLatest } from '../hooks/useLatest';
import { matchesKeyword } from '../lib/format';
import type { Task } from '../types';
import { Card } from './Card';

interface Props {
  feedRef: RefObject<HTMLDivElement | null>;
  entries: Entry[];
  loading: boolean;
  done: boolean;
  error: string;
  filtered: boolean; // 有筛选/搜索条件
  keywords: string[];
  highlight: RegExp | null;
  researchByItem: Record<string, Task>;
  onResearch?: (uid: string) => void;
  onLoadMore: () => void;
  onRetry: () => void;
}

export function Feed({ feedRef, entries, loading, done, error, filtered, keywords, highlight, researchByItem, onResearch, onLoadMore, onRetry }: Props) {
  const moreRef = useRef<HTMLButtonElement>(null);
  const onLoadMoreRef = useLatest(onLoadMore);
  const canAutoLoad = useLatest(!done && !error && entries.length > 0);

  // 无限滚动：底部按钮进入视口前 400px 就开始加载下一页
  useEffect(() => {
    const el = moreRef.current;
    if (!el) return;
    const io = new IntersectionObserver(
      (es) => {
        if (es[0].isIntersecting && canAutoLoad.current) onLoadMoreRef.current();
      },
      { rootMargin: '400px' },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [onLoadMoreRef, canAutoLoad]);

  const empty = !entries.length;

  return (
    <>
      <div className="feed" ref={feedRef}>
        {entries.map(({ item, live }) => (
          // key 告诉 React "这是同一条消息"。用 uid 而不是数组下标：
          // 新消息插到最前面时，其他卡片的 key 不变，React 只新建一张卡。
          <Card
            key={item.uid}
            item={item}
            live={live}
            keywordHit={matchesKeyword(item, keywords)}
            highlight={highlight}
            task={researchByItem[item.uid]}
            onResearch={onResearch}
          />
        ))}
      </div>

      {/* 四种状态分开处理：首次加载中 / 加载失败 / 真的没消息 / 筛选后没结果 */}
      {empty && loading && <div className="empty">加载中…</div>}
      {error && (
        <div className={empty ? 'empty error' : 'loading-row empty error'} role="alert">
          加载失败：{error}
          <br />
          <button className="iconbtn" onClick={onRetry}>
            重试
          </button>
        </div>
      )}
      {empty && !loading && !error && <div className="empty">{filtered ? '没有符合条件的消息' : '暂无消息'}</div>}
      {!empty && loading && <div className="loading-row">加载中…</div>}

      <button ref={moreRef} className="iconbtn more" hidden={done || !!error || empty} onClick={onLoadMore}>
        加载更多
      </button>
    </>
  );
}
