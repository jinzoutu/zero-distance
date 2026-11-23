import { memo } from 'react';
import { exchangeTag, KIND_LABEL } from '../lib/format';
import { TASK_STATUS } from '../lib/research';
import type { Item, Task } from '../types';
import { RichText } from './RichText';
import { TimeAgo } from './TimeAgo';

interface Props {
  item: Item;
  live: boolean; // 实时推来的：闪一下
  keywordHit: boolean; // 命中提醒关键词：黄色高亮
  highlight: RegExp | null;
  task?: Task; // 这条消息对应的研究任务（如果有）
  onResearch?: (uid: string) => void;
}

// memo：只有 props 变了才重新渲染这张卡。
// 列表有几百张卡时，来一条新消息只渲染新的那一张，其他卡片直接复用。
export const Card = memo(function Card({ item: it, live, keywordHit, highlight, task, onResearch }: Props) {
  const tag = exchangeTag(it);
  const className = `card k-${it.kind}` + (keywordHit ? ' kw' : '') + (live ? ' new' : '');
  return (
    <article className={className} data-uid={it.uid}>
      <div className="head">
        <span className={`kind ${it.kind}`}>{KIND_LABEL[it.kind] ?? it.kind}</span>
        {tag && <span className={`tag ${tag.cls}`}>{tag.label}</span>}
        <span className="src-name">{it.source}</span>
        {it.note && <span className="note">{it.note}</span>}
        <TimeAgo ts={it.published} />
      </div>
      <div className="text">
        <RichText text={it.text} highlight={highlight} />
      </div>
      {(it.stats || it.url || onResearch || task) && (
        <div className="foot">
          {it.stats && <span>{it.stats}</span>}
          {task ? (
            <a className={`rs-chip t-${TASK_STATUS[task.status].tone}`} href={`#/research/${task.id}`}>
              🔬 {task.status === 'done' && task.result ? (task.result.outcome === 'pushed' ? '已研究 · 已推送' : '已研究 · 已存档') : TASK_STATUS[task.status].label}
            </a>
          ) : (
            onResearch && (
              <button className="rs-btn" onClick={() => onResearch(it.uid)} aria-label={`研究这条消息：${it.source}`}>
                🔬 研究
              </button>
            )
          )}
          {it.url && (
            <a href={it.url} target="_blank" rel="noopener noreferrer">
              原文 ↗
            </a>
          )}
        </div>
      )}
    </article>
  );
});
