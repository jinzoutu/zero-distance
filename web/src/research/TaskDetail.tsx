import { forwardRef } from 'react';
import { KIND_LABEL } from '../lib/format';
import { ACTIVE, TASK_STATUS, VERDICT, duration, hms } from '../lib/research';
import type { AssessOutput, Task, VerifyOutput } from '../types';
import { ActionPanel, type RunAction } from './ActionPanel';
import { Icon } from './Icon';
import { Pipeline } from './Pipeline';
import { Confidence, Timeline } from './Timeline';

interface Props {
  task: Task;
  now: number;
  busy: boolean;
  run: RunAction;
  onBack: () => void;
}

/** 任务详情：从上到下是「全局 → 需要我做的 → 结论 → 细节」。 */
export const TaskDetail = forwardRef<HTMLHeadingElement, Props>(function TaskDetail({ task: t, now, busy, run, onBack }, headingRef) {
  const st = TASK_STATUS[t.status];
  const end = t.finished ?? (ACTIVE.includes(t.status) ? now : t.updated);
  return (
    <article className="detail" aria-labelledby="task-title">
      <button className="back" onClick={onBack}>
        ← 任务列表
      </button>
      <header className="d-head">
        <div className="d-status">
          <span className={`pill t-${st.tone}`}>
            <Icon name={st.icon} />
            {st.label}
          </span>
          <span className="muted">
            {t.reason} · {hms(t.created)} · 用时 {duration(Math.max(0, end - t.created))}
          </span>
          {t.mode === 'mock' && <span className="chip mock">模拟回放</span>}
          {ACTIVE.includes(t.status) && t.status !== 'waiting_human' && (
            <button className="btn ghost sm" disabled={busy} onClick={() => run('cancel')}>
              取消任务
            </button>
          )}
        </div>
        <h1 id="task-title" ref={headingRef} tabIndex={-1}>
          {t.title}
        </h1>
        <blockquote className="trigger">
          <span className={`kind ${t.item.kind}`}>{KIND_LABEL[t.item.kind] ?? t.item.kind}</span>
          <strong>{t.item.source}</strong>
          <span className="tt">{t.item.text}</span>
          {t.item.url && (
            <a href={t.item.url} target="_blank" rel="noopener noreferrer">
              原文 ↗
            </a>
          )}
        </blockquote>
      </header>

      <Pipeline task={t} now={now} />
      <ActionPanel task={t} now={now} busy={busy} run={run} />
      <Conclusion task={t} />
      <Timeline task={t} now={now} />
      {t.usage.input > 0 && (
        <p className="usage muted small">
          用量：输入 {t.usage.input.toLocaleString()} · 输出 {t.usage.output.toLocaleString()} tokens
          {t.mode === 'claude' ? ` · 约 US$${t.usage.cost.toFixed(4)}` : ' · 模拟模式不计费'}
        </p>
      )}
    </article>
  );
});

/** 结论卡：把散落在各步骤里的关键结果汇总成一张卡。简报在主笔写作时就开始实时出现。 */
function Conclusion({ task: t }: { task: Task }) {
  const [, v, a, w] = t.steps;
  const verify = v.status === 'done' ? (v.output as unknown as VerifyOutput) : null;
  const assess = a.status === 'done' ? (a.output as unknown as AssessOutput) : null;
  const brief = t.result?.brief || w.text;
  if (!verify && !assess && !brief && v.status !== 'skipped') return null;
  return (
    <section className="conclusion" aria-label="结论">
      <h2 className="sec-h">结论</h2>
      <div className="out">
        {verify ? (
          <>
            <span className={`chip t-${VERDICT[verify.verdict].tone}`}>{VERDICT[verify.verdict].label}</span>
            <Confidence value={verify.confidence} />
          </>
        ) : (
          v.status === 'skipped' && <span className="chip t-human">未核实（核查已跳过）</span>
        )}
        {assess && (
          <>
            <span className={`chip dir-${assess.direction}`}>{assess.direction}</span>
            <span className={`chip prio-${assess.priority}`}>{assess.priority}</span>
            {assess.assets.map((x) => (
              <span key={x} className="chip asset">
                {x}
              </span>
            ))}
          </>
        )}
        {t.result && (
          <span className={`chip t-${t.result.outcome === 'pushed' ? 'ok' : 'muted'}`}>
            {t.result.outcome === 'pushed' ? `已推送 → ${t.result.channel}` : '已存档，未推送'}
          </span>
        )}
      </div>
      {/* 等待确认时简报已经在审批卡里（可编辑），这里不重复显示 */}
      {brief && t.status !== 'waiting_human' && <pre className="brief-view">{brief}</pre>}
    </section>
  );
}
