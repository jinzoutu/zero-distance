import { STEP_STATUS, VERDICT, duration, hms, stepDuration } from '../lib/research';
import type { AssessOutput, RelatedItem, Step, Task, TaskLog, VerifyOutput } from '../types';
import { Icon } from './Icon';

/**
 * 时间线：按步骤分组（像 CI 日志），每组里是这一步的日志 + 流式输出 + 结构化结果。
 * 流式文本区域 aria-live="off"：读屏不念流式文字，只念状态转换（见 useAnnouncer）。
 */
export function Timeline({ task: t, now }: { task: Task; now: number }) {
  // 重新核查会开始新一轮：之前几轮的记录收进折叠块，不丢、也不和这一轮混在一起
  const cur = t.logs.filter((l) => (l.round ?? 0) === t.rechecks);
  const past = Array.from({ length: t.rechecks }, (_, r) => t.logs.filter((l) => (l.round ?? 0) === r));
  const general = cur.filter((l) => !l.step);
  return (
    <section className="timeline" aria-label="时间线">
      <h2 className="sec-h">时间线</h2>
      {past.map((logs, r) => (
        <details key={r} className="tl-step tl-round">
          <summary>
            <span className="who">第 {r + 1} 轮</span>
            <span className="what">{logs.length} 条记录</span>
          </summary>
          <div className="tl-body">
            {logs.map((l, i) => (
              <LogLine key={i} log={l} agent={t.steps.find((s) => s.id === l.step)?.agent} />
            ))}
          </div>
        </details>
      ))}
      {general.slice(0, 1).map((l, i) => (
        <LogLine key={'g' + i} log={l} />
      ))}
      {t.steps.map((s) => {
        const logs = cur.filter((l) => l.step === s.id);
        if (s.status === 'pending' && !logs.length) return null;
        return <StepBlock key={s.id} step={s} logs={logs} now={now} />;
      })}
      {general.slice(1).map((l, i) => (
        <LogLine key={'e' + i} log={l} />
      ))}
    </section>
  );
}

function StepBlock({ step: s, logs, now }: { step: Step; logs: TaskLog[]; now: number }) {
  const st = STEP_STATUS[s.status];
  const live = s.status === 'running';
  return (
    <details className={`tl-step t-${st.tone} s-${s.status}`} open>
      <summary>
        <span className="pl-icon sm">
          <Icon name={st.icon} />
        </span>
        <span className="who">{s.agent}</span>
        <span className="what">{s.label}</span>
        <span className="st">{st.label}</span>
        {s.started && <span className="dur">{duration(stepDuration(s, now))}</span>}
      </summary>
      <div className="tl-body">
        {logs.map((l, i) => (
          <LogLine key={i} log={l} />
        ))}
        {(s.text || live) && s.id !== 'collect' && s.id !== 'gate' && s.id !== 'publish' && (
          <div className={'stream' + (s.id === 'write' ? ' brief' : '')} aria-live="off" aria-busy={live}>
            {s.text}
            {live && <span className="caret" aria-hidden="true" />}
          </div>
        )}
        <StepOutput step={s} />
      </div>
    </details>
  );
}

function LogLine({ log: l, agent }: { log: TaskLog; agent?: string }) {
  const icon = l.level === 'error' ? 'x' : l.level === 'retry' ? 'retry' : l.level === 'human' ? 'hand' : 'dot';
  return (
    <div className={`log lv-${l.level}`}>
      <time>{hms(l.ts)}</time>
      <Icon name={icon} />
      <span>
        {agent && <b>{agent} · </b>}
        {l.msg}
      </span>
    </div>
  );
}

function StepOutput({ step: s }: { step: Step }) {
  const o = s.output;
  if (s.id === 'collect' && s.status === 'running' && s.text) {
    // 搜集中：边找边列出来
    return <pre className="stream mono">{s.text}</pre>;
  }
  if (!o) return null;
  if (s.id === 'collect') {
    const items = (o.items as RelatedItem[]) ?? [];
    if (!items.length) return <p className="muted small">本地资讯库里没有找到相关消息。</p>;
    return (
      <ul className="related">
        {items.map((r) => (
          <li key={r.uid}>
            <span className={`kind ${r.kind}`}>{r.source}</span>
            <span className="rt">{r.text}</span>
          </li>
        ))}
      </ul>
    );
  }
  if (s.id === 'verify' && 'verdict' in o) {
    const v = o as unknown as VerifyOutput;
    const vm = VERDICT[v.verdict];
    return (
      <div className="out">
        <span className={`chip t-${vm.tone}`}>{vm.label}</span>
        <Confidence value={v.confidence} />
        {v.conflicts.length > 0 && (
          <ul className="points">
            {v.conflicts.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        )}
      </div>
    );
  }
  if (s.id === 'assess' && 'priority' in o) {
    const a = o as unknown as AssessOutput;
    return (
      <div className="out">
        <span className={`chip dir-${a.direction}`}>{a.direction}</span>
        <span className={`chip prio-${a.priority}`}>{a.priority}</span>
        <span className="chip">影响{a.magnitude}</span>
        <span className="chip">{a.horizon}</span>
        {a.assets.map((x) => (
          <span key={x} className="chip asset">
            {x}
          </span>
        ))}
        {a.risk && <p className="risk">风险：{a.risk}</p>}
      </div>
    );
  }
  if (s.id === 'gate' && o.decision) {
    return (
      <p className="muted small">
        决定：{o.decision === 'push' ? '推送' : '存档'} · 由{String(o.by)}
        {o.reason ? ` · ${String(o.reason)}` : ''}
      </p>
    );
  }
  return null;
}

export function Confidence({ value }: { value: number }) {
  const pct = Math.round(value * 100);
  return (
    <span className="conf" role="meter" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label="置信度">
      <span className="conf-bar" aria-hidden="true">
        <span style={{ width: pct + '%' }} />
      </span>
      置信度 {pct}%
    </span>
  );
}
