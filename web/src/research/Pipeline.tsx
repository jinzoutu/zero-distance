import { STEP_STATUS, duration, stepDuration } from '../lib/research';
import type { Step, Task } from '../types';
import { Icon } from './Icon';

/**
 * 流水线视图：6 个 agent 节点排成一行。一眼看出「走到哪一步了、哪一步出问题了」。
 * 用 <ol>：顺序本身就是信息，读屏会念「第 2 项，共 6 项」。
 */
export function Pipeline({ task, now }: { task: Task; now: number }) {
  return (
    <ol className="pipeline" aria-label="研究流水线">
      {task.steps.map((s, i) => {
        const st = STEP_STATUS[s.status];
        const active = s.status === 'running' || s.status === 'retrying' || s.status === 'waiting' || s.status === 'failed';
        const meta = stepMeta(s, now);
        // 连接线：上一步完成（或跳过）就点亮；下一步正在跑就流动
        const linkDone = i > 0 && ['done', 'skipped'].includes(task.steps[i - 1].status);
        return (
          <li
            key={s.id}
            className={`pl-node t-${st.tone} s-${s.status}` + (linkDone ? ' link-on' : '')}
            aria-current={active ? 'step' : undefined}
            aria-label={`${s.agent}，${st.label}${meta ? '，' + meta : ''}`}
          >
            <span className="pl-icon">
              <Icon name={st.icon} />
            </span>
            <span className="pl-agent">{s.agent}</span>
            <span className="pl-meta" aria-hidden="true">
              {meta || st.label}
            </span>
          </li>
        );
      })}
    </ol>
  );
}

function stepMeta(s: Step, now: number): string {
  if (s.status === 'retrying') return `第 ${s.attempts + 1} 次 · ${Math.max(0, Math.ceil((s.retry_at ?? now) - now))}s`;
  if (s.status === 'waiting') return '等你确认';
  if (s.status === 'skipped') return '已跳过';
  if (s.status === 'failed') return s.error?.message.slice(0, 10) ?? '失败';
  if (s.status === 'running' || s.status === 'done') {
    const d = duration(stepDuration(s, now));
    return s.attempts > 1 ? `${d} · ${s.attempts} 次` : d;
  }
  return '';
}
