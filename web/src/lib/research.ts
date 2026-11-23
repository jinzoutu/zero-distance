// AI 研究员的「状态词典」：每个状态的文案、图标、语气集中在这里。
// 界面上任何地方显示状态都查这张表，保证同一个状态在列表、流水线、时间线里说的是同一句话。
import type { Step, StepStatus, Task, TaskStatus, Verdict } from '../types';

export type Tone = 'run' | 'human' | 'ok' | 'fail' | 'idle' | 'muted';
export type IconName = 'spinner' | 'check' | 'x' | 'hand' | 'clock' | 'skip' | 'dot' | 'retry' | 'slash' | 'pause';

export const TASK_STATUS: Record<TaskStatus, { label: string; tone: Tone; icon: IconName }> = {
  queued: { label: '排队中', tone: 'idle', icon: 'clock' },
  scheduled: { label: '计划中', tone: 'idle', icon: 'clock' },
  running: { label: '进行中', tone: 'run', icon: 'spinner' },
  waiting_human: { label: '需要你确认', tone: 'human', icon: 'hand' },
  done: { label: '已完成', tone: 'ok', icon: 'check' },
  failed: { label: '失败', tone: 'fail', icon: 'x' },
  cancelled: { label: '已取消', tone: 'muted', icon: 'slash' },
};

export const STEP_STATUS: Record<StepStatus, { label: string; tone: Tone; icon: IconName }> = {
  pending: { label: '未开始', tone: 'muted', icon: 'dot' },
  running: { label: '进行中', tone: 'run', icon: 'spinner' },
  retrying: { label: '等待重试', tone: 'run', icon: 'retry' },
  waiting: { label: '等你确认', tone: 'human', icon: 'hand' },
  done: { label: '已完成', tone: 'ok', icon: 'check' },
  failed: { label: '失败', tone: 'fail', icon: 'x' },
  skipped: { label: '已跳过', tone: 'muted', icon: 'skip' },
  cancelled: { label: '已取消', tone: 'muted', icon: 'slash' },
};

export const VERDICT: Record<Verdict, { label: string; tone: Tone }> = {
  confirmed: { label: '已证实', tone: 'ok' },
  likely: { label: '大概率属实', tone: 'ok' },
  unverified: { label: '未核实', tone: 'human' },
  conflicting: { label: '证据冲突', tone: 'human' },
  false: { label: '不实', tone: 'fail' },
};

/** 列表分组：顺序就是注意力的顺序（设计文档 1）。 */
export const GROUPS: { key: string; label: string; match: (t: Task) => boolean }[] = [
  { key: 'human', label: '需要你处理', match: (t) => t.status === 'waiting_human' },
  { key: 'active', label: '进行中', match: (t) => t.status === 'running' },
  { key: 'pending', label: '排队 / 计划中', match: (t) => t.status === 'queued' || t.status === 'scheduled' },
  { key: 'failed', label: '失败', match: (t) => t.status === 'failed' },
  { key: 'done', label: '已完成', match: (t) => t.status === 'done' || t.status === 'cancelled' },
];

export function groupTasks(list: Task[]) {
  return GROUPS.map((g) => ({ ...g, tasks: list.filter(g.match) })).filter((g) => g.tasks.length);
}

export const currentStep = (t: Task): Step | undefined =>
  t.steps.find((s) => ['running', 'retrying', 'waiting', 'failed'].includes(s.status));

/** 列表里一行的状态短语：一眼看出「在干什么 / 卡在哪 / 结果是什么」。 */
export function statusLine(t: Task, now: number): string {
  const cur = currentStep(t);
  switch (t.status) {
    case 'running':
      if (cur?.status === 'retrying' && cur.retry_at)
        return `${cur.agent} 遇到问题，${Math.max(0, Math.ceil(cur.retry_at - now))} 秒后重试`;
      if (cur?.id === 'publish' && cur.retry_at) return `${Math.max(0, Math.ceil(cur.retry_at - now))} 秒后推送，可撤销`;
      return cur ? `${cur.agent} 正在${cur.label}…` : '启动中…';
    case 'waiting_human':
      return t.human ? `${t.human.title} · 剩 ${countdown(t.human.deadline - now)}` : '需要你确认';
    case 'failed':
      return t.error ? `${agentOf(t, t.error.step)}失败：${t.error.message}` : '失败';
    case 'done':
      return t.result?.outcome === 'pushed' ? `已推送 · ${t.result.by === '规则' ? '自动' : '人工确认'}` : '已存档，未推送';
    case 'scheduled':
      return t.not_before ? `${Math.max(0, Math.ceil(t.not_before - now))} 秒后重新核查` : '计划中';
    case 'queued':
      return '排队中，等待空闲的 agent';
    case 'cancelled':
      return '已取消';
  }
}

export const agentOf = (t: Task, id: string | null) => t.steps.find((s) => s.id === id)?.agent ?? '';

export function countdown(sec: number): string {
  const s = Math.max(0, Math.round(sec));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

export function duration(sec: number): string {
  if (sec < 10) return sec.toFixed(1) + ' 秒';
  if (sec < 60) return Math.round(sec) + ' 秒';
  return `${Math.floor(sec / 60)} 分 ${Math.round(sec % 60)} 秒`;
}

export const stepDuration = (s: Step, now: number) =>
  s.started
    ? Math.max(0, (s.finished ?? (s.status === 'running' || s.status === 'retrying' || s.status === 'waiting' ? now : s.started)) - s.started)
    : 0;

export const hms = (ts: number) =>
  new Date(ts * 1000).toLocaleTimeString('zh-CN', { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });

export const ACTIVE: TaskStatus[] = ['queued', 'scheduled', 'running', 'waiting_human'];
