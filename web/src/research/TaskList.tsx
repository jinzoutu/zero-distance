import { memo } from 'react';
import { STEP_STATUS, TASK_STATUS, groupTasks, statusLine } from '../lib/research';
import type { Task } from '../types';
import { Icon } from './Icon';
import { TimeAgo } from '../components/TimeAgo';

interface Props {
  list: Task[];
  selected: string | null;
  now: number;
  onSelect: (id: string) => void;
}

export function TaskList({ list, selected, now, onSelect }: Props) {
  const groups = groupTasks(list);
  if (!list.length) {
    return (
      <div className="rs-empty">
        <p>还没有研究任务。</p>
        <p className="hint">
          交易所公告、命中关键词的消息会自动启动研究；也可以在资讯流里对任意一条点「研究」，或者点右上角「▶ 演示」跑一个演示场景。
        </p>
      </div>
    );
  }
  return (
    <nav className="tasklist" aria-label="研究任务">
      {groups.map((g) => (
        <section key={g.key} className={`tl-group g-${g.key}`} aria-labelledby={`grp-${g.key}`}>
          <h2 id={`grp-${g.key}`}>
            {g.label} <span className="n">{g.tasks.length}</span>
          </h2>
          <ul>
            {g.tasks.map((t) => (
              <li key={t.id}>
                <TaskRow task={t} active={t.id === selected} now={now} onSelect={onSelect} />
              </li>
            ))}
          </ul>
        </section>
      ))}
      <p className="kbd-hint" aria-hidden="true">
        <kbd>j</kbd>/<kbd>k</kbd> 切换任务
      </p>
    </nav>
  );
}

// memo：任务列表随时在变（每秒倒计时、流式文本），没变的行不重画
const TaskRow = memo(function TaskRow({ task: t, active, now, onSelect }: { task: Task; active: boolean; now: number; onSelect: (id: string) => void }) {
  const st = TASK_STATUS[t.status];
  return (
    <button
      className={`tl-row t-${st.tone}` + (active ? ' on' : '')}
      aria-current={active ? 'true' : undefined}
      data-task={t.id}
      onClick={() => onSelect(t.id)}
    >
      <span className="tl-icon">
        <Icon name={st.icon} />
      </span>
      <span className="tl-main">
        <span className="tl-title">{t.title}</span>
        <span className="tl-status">
          <span className="sr-only">{st.label}：</span>
          {statusLine(t, now)}
        </span>
        <span className="tl-foot">
          <span className="tl-src">{t.item.source}</span>
          <TimeAgo ts={t.created} />
          <span className="tl-dots" aria-hidden="true">
            {t.steps.map((s) => (
              <span key={s.id} className={`d t-${STEP_STATUS[s.status].tone} s-${s.status}`} />
            ))}
          </span>
        </span>
      </span>
    </button>
  );
});
