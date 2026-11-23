import { useEffect, useRef, useState } from 'react';
import type { Research } from '../hooks/useResearch';

/**
 * 系统状态栏：回答「系统整体怎么样」—— 用的什么模型、agent 忙不忙、有没有排队、有几件事等我。
 * 每一项都是「标签 + 数值」，读屏按顺序念出来就是一句完整的状态说明。
 */
export function SystemBar({ research: r, onScenario }: { research: Research; onScenario: (id: string) => void }) {
  const info = r.info;
  const running = r.list.filter((t) => t.status === 'running').length;
  const queued = r.list.filter((t) => t.status === 'queued' || t.status === 'scheduled').length;
  const waiting = r.list.filter((t) => t.status === 'waiting_human').length;
  const day = Date.now() / 1000 - 86400;
  const recent = r.list.filter((t) => t.created > day);
  const tokens = recent.reduce((n, t) => n + t.usage.input + t.usage.output, 0);
  const cost = recent.reduce((n, t) => n + t.usage.cost, 0);

  return (
    <div className="sysbar-wrap">
    <div className="sysbar" role="group" aria-label="系统状态">
      {info && (
        <span className={'sys mode-' + info.mode} title={info.mode === 'mock' ? '没有 ANTHROPIC_API_KEY：按剧本回放，不调用模型' : '调用 Claude API'}>
          <span className="k">模型</span>
          <span className="v">{info.mode === 'mock' ? '模拟回放' : info.model}</span>
        </span>
      )}
      <span className={'sys' + (info && running >= info.max_concurrent ? ' full' : '')}>
        <span className="k">agent</span>
        <span className="v">
          {running}/{info?.max_concurrent ?? '–'} 忙
        </span>
      </span>
      <span className="sys">
        <span className="k">排队</span>
        <span className="v">{queued}</span>
      </span>
      <span className={'sys' + (waiting ? ' human' : '')}>
        <span className="k">待你处理</span>
        <span className="v">{waiting}</span>
      </span>
      <span className="sys">
        <span className="k">24h 用量</span>
        <span className="v">
          {tokens >= 1000 ? (tokens / 1000).toFixed(1) + 'k' : tokens} tok
          {info?.mode === 'claude' && cost > 0 ? ` · US$${cost.toFixed(3)}` : ''}
        </span>
      </span>
      {info && !info.telegram && (
        <span className="sys" title="没有配置 Telegram【AI 分析】bot，推送只显示在页面上">
          <span className="k">推送</span>
          <span className="v">仅页面</span>
        </span>
      )}
    </div>
      {/* 演示按钮放在可横向滚动的状态栏外面：小屏上状态栏会滚动，按钮不能被滚出视野 */}
      <DemoMenu scenarios={r.scenarios} onPick={onScenario} />
    </div>
  );
}

function DemoMenu({ scenarios, onPick }: { scenarios: Research['scenarios']; onPick: (id: string) => void }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const btnRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false);
        btnRef.current?.focus();
      }
    };
    document.addEventListener('mousedown', onDoc);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDoc);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);
  if (!scenarios.length) return null;
  return (
    <div className="demo" ref={ref}>
      <button ref={btnRef} className="btn secondary sm" aria-expanded={open} aria-controls="demo-menu" onClick={() => setOpen((o) => !o)}>
        ▶ 演示
      </button>
      {open && (
        <ul id="demo-menu" className="menu" aria-label="演示场景">
          {scenarios.map((s, i) => (
            <li key={s.id}>
              <button
                autoFocus={i === 0}
                onClick={() => {
                  setOpen(false);
                  onPick(s.id);
                }}
              >
                <strong>{s.label}</strong>
                <span>{s.desc}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
