import { useEffect, useId, useState } from 'react';
import { agentOf, countdown, hms } from '../lib/research';
import type { ResearchAction, Task } from '../types';

export type RunAction = (action: ResearchAction, extra?: Record<string, unknown>) => Promise<boolean>;

/**
 * 行动区：「需要我做什么」永远在这里，位于流水线和时间线之间（设计文档 1）。
 * 按任务状态只出现一种卡片：审批 / 失败 / 撤销 / 自动重试中 / 排队 / 计划中。
 */
export function ActionPanel({ task: t, now, busy, run }: { task: Task; now: number; busy: boolean; run: RunAction }) {
  const pub = t.steps.find((s) => s.id === 'publish')!;
  const retrying = t.steps.find((s) => s.status === 'retrying');

  if (t.status === 'waiting_human' && t.human) return <HumanCard task={t} now={now} busy={busy} run={run} />;
  if (t.status === 'failed' && t.error) return <FailCard task={t} busy={busy} run={run} />;

  if (t.status === 'running' && pub.status === 'running' && pub.retry_at) {
    const left = Math.max(0, pub.retry_at - now);
    return (
      <div className="action undo" role="region" aria-label="即将推送">
        <div className="undo-bar" style={{ ['--p' as string]: `${Math.min(100, (left / 5) * 100)}%` }} aria-hidden="true" />
        <p>
          <strong>{Math.ceil(left)} 秒后推送</strong>，推送后无法撤回。
        </p>
        <button className="btn secondary" disabled={busy} onClick={() => run('undo')}>
          撤销
        </button>
      </div>
    );
  }
  if (retrying?.retry_at) {
    return (
      <div className="action info" role="status">
        <p>
          <strong>{retrying.agent}</strong>遇到「{retrying.error?.message}」，{Math.max(0, Math.ceil(retrying.retry_at - now))} 秒后自动重试
          （第 {retrying.attempts + 1} 次）。<span className="muted">无需操作。</span>
        </p>
      </div>
    );
  }
  if (t.status === 'scheduled' && t.not_before) {
    return (
      <div className="action info">
        <p>
          将于 {hms(t.not_before)} 重新核查（还有 {Math.max(0, Math.ceil(t.not_before - now))} 秒）。到时会重新搜集消息，看看有没有新证据。
        </p>
        <button className="btn ghost" disabled={busy} onClick={() => run('cancel')}>
          取消任务
        </button>
      </div>
    );
  }
  if (t.status === 'queued') {
    return (
      <div className="action info">
        <p>排队中：所有 agent 都在忙，空出来就开始。</p>
      </div>
    );
  }
  return null;
}

function HumanCard({ task: t, now, busy, run }: { task: Task; now: number; busy: boolean; run: RunAction }) {
  const h = t.human!;
  const [brief, setBrief] = useState(h.brief);
  const id = useId();
  // 新的问题（比如撤销后重新问）时重置编辑框
  useEffect(() => setBrief(h.brief), [h.id, h.brief]);
  const left = h.deadline - now;
  const edited = brief.trim() !== h.brief.trim();

  return (
    <section className={`action human k-${h.kind}`} aria-labelledby={`${id}-t`}>
      <header>
        <h3 id={`${id}-t`}>{h.title}</h3>
        <span className={'deadline' + (left < 60 ? ' urgent' : '')}>
          剩 <strong>{countdown(left)}</strong>
        </span>
      </header>
      <p className="q">{h.question}</p>
      {h.points.length > 0 && (
        <ul className="points">
          {h.points.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}
      <label className="brief-label" htmlFor={`${id}-b`}>
        {h.editable ? '要推送的简报（可以直接修改）' : '简报'}
      </label>
      {h.editable ? (
        <textarea id={`${id}-b`} className="brief-edit" value={brief} onChange={(e) => setBrief(e.target.value)} rows={5} />
      ) : (
        <pre id={`${id}-b`} className="brief-view">
          {h.brief}
        </pre>
      )}
      <div className="opts">
        {h.options.map((o) => (
          <button
            key={o.id}
            className={`btn ${o.style}`}
            disabled={busy}
            aria-describedby={o.hint ? `${id}-${o.id}` : undefined}
            onClick={() => run(o.id, { human_id: h.id, ...(h.editable && edited ? { brief } : {}) })}
          >
            {o.id === 'push' && edited ? o.label + '（已修改）' : o.label}
            {o.hint && (
              <span className="hint" id={`${id}-${o.id}`}>
                {o.hint}
              </span>
            )}
          </button>
        ))}
      </div>
      <p className="fineprint">
        {countdown(left)} 后未处理将自动<strong>存档，不会推送</strong>（推送收不回，不推送最多是错过一次提醒）。
      </p>
    </section>
  );
}

function FailCard({ task: t, busy, run }: { task: Task; busy: boolean; run: RunAction }) {
  const e = t.error!;
  const agent = agentOf(t, e.step);
  return (
    <section className="action fail" aria-label="任务失败">
      <h3>
        {agent ? `${agent}失败：` : '失败：'}
        {e.message}
      </h3>
      {e.hint && <p className="q">{e.hint}</p>}
      {e.raw && (
        <details>
          <summary>原始错误</summary>
          <code>{e.raw}</code>
        </details>
      )}
      <div className="opts">
        <button className="btn primary" disabled={busy} onClick={() => run('retry')}>
          重试{agent}
          <span className="hint">之前完成的步骤不重跑</span>
        </button>
        {e.skippable && (
          <button className="btn secondary" disabled={busy} onClick={() => run('skip')}>
            跳过这一步继续
            <span className="hint">后续结论会标为「未经{t.steps.find((s) => s.id === e.step)?.label}」</span>
          </button>
        )}
        <button className="btn ghost" disabled={busy} onClick={() => run('cancel')}>
          取消任务
        </button>
      </div>
    </section>
  );
}
