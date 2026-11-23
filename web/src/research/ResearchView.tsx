import { useCallback, useEffect, useRef, useState } from 'react';
import { researchAction, runScenario } from '../api';
import { useClock } from '../hooks/useClock';
import type { Research } from '../hooks/useResearch';
import { groupTasks } from '../lib/research';
import type { ResearchAction } from '../types';
import { SystemBar } from './SystemBar';
import { TaskDetail } from './TaskDetail';
import { TaskList } from './TaskList';

interface Props {
  research: Research;
  taskId: string | null;
  navigate: (to: string) => void;
  toast: (msg: string) => void;
}

/**
 * 双栏：左边任务列表，右边任务详情。小屏（< 900px）变成两页：列表 ↔ 详情。
 * 键盘：j/k 切换任务，Esc 回到列表（小屏）。
 */
export function ResearchView({ research: r, taskId, navigate, toast }: Props) {
  const anyActive = r.list.some((t) => ['running', 'waiting_human', 'scheduled'].includes(t.status));
  const now = useClock(anyActive, r.skew);
  const task = taskId ? r.tasks[taskId] : undefined;
  const headingRef = useRef<HTMLHeadingElement>(null);
  const focusOnOpen = useRef(false);
  const [busy, setBusy] = useState(false);

  // 用户主动打开一个任务时，焦点移到详情标题，读屏从标题开始读。
  // 任务自己状态变化时（比如进入「需要确认」）不移焦点 —— 用户可能正在看别的。
  const select = useCallback(
    (id: string) => {
      focusOnOpen.current = true;
      navigate(`#/research/${id}`);
    },
    [navigate],
  );
  useEffect(() => {
    if (focusOnOpen.current && task) {
      focusOnOpen.current = false;
      headingRef.current?.focus();
    }
  }, [taskId, task]);

  // 大屏上没选任务时，默认打开最需要关注的那个
  useEffect(() => {
    if (!taskId && r.list.length && window.matchMedia('(min-width: 900px)').matches) {
      const first = groupTasks(r.list)[0]?.tasks[0];
      if (first) navigate(`#/research/${first.id}`);
    }
  }, [taskId, r.list, navigate]);

  // j / k / Esc
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (el.closest('input, textarea, select, [contenteditable]') || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === 'Escape' && taskId) {
        navigate('#/research');
        return;
      }
      if (e.key !== 'j' && e.key !== 'k') return;
      const order = groupTasks(r.list).flatMap((g) => g.tasks);
      if (!order.length) return;
      const i = order.findIndex((t) => t.id === taskId);
      const next = e.key === 'j' ? Math.min(order.length - 1, i + 1) : Math.max(0, i - 1);
      select(order[next].id);
      document.querySelector(`[data-task="${order[next].id}"]`)?.scrollIntoView({ block: 'nearest' });
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [r.list, taskId, navigate, select]);

  const run = useCallback(
    async (action: ResearchAction, extra?: Record<string, unknown>) => {
      if (!taskId) return false;
      setBusy(true);
      try {
        await researchAction(taskId, action, extra);
        return true;
      } catch (e) {
        // 409：别的标签页 / 超时已经处理过了。告诉用户发生了什么，而不是静默失败
        toast(e instanceof Error ? e.message : String(e));
        return false;
      } finally {
        setBusy(false);
      }
    },
    [taskId, toast],
  );

  const onScenario = useCallback(
    async (id: string) => {
      try {
        await runScenario(id);
        toast('演示场景已注入，几秒后出现在列表里');
      } catch (e) {
        toast(e instanceof Error ? e.message : String(e));
      }
    },
    [toast],
  );

  return (
    <div className="research">
      <SystemBar research={r} onScenario={onScenario} />
      {r.error && !r.loaded ? (
        <div className="empty error" role="alert">
          加载失败：{r.error}
          <br />
          <button className="iconbtn" onClick={r.reload}>
            重试
          </button>
        </div>
      ) : !r.loaded ? (
        <div className="empty">加载中…</div>
      ) : (
        <div className={'rs-layout' + (task ? ' has-sel' : '')}>
          <div className="rs-list">
            <TaskList list={r.list} selected={taskId} now={now} onSelect={select} />
          </div>
          <div className="rs-detail">
            {task ? (
              <TaskDetail ref={headingRef} task={task} now={now} busy={busy} run={run} onBack={() => navigate('#/research')} />
            ) : taskId ? (
              <div className="rs-empty">
                <p>找不到这个任务（可能已超过保留期限被清理）。</p>
              </div>
            ) : (
              <div className="rs-empty">
                <p>选择左边的一个任务查看详情。</p>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
