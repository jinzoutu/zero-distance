// 后端接口返回的数据形状。写成类型之后，编辑器会在你拼错字段名时直接报错。
// 对照：monitor/models.py 的 Item.to_dict() 和 monitor/web.py 的 /api/status。

export type Kind = 'tweet' | 'exchange' | 'news';

export interface Item {
  uid: string;
  kind: Kind;
  source: string;
  author?: string;
  text: string;
  url?: string;
  published: number; // Unix 秒
  note?: string;
  stats?: string;
}

export interface SourceStatus {
  name: string;
  interval: number;
  last_ok: number | null;
  error: string;
  new_total: number;
}

export interface Status {
  now: number;
  started: number;
  today: Partial<Record<Kind, number>>;
  sources: SourceStatus[];
}

// ---------------------------------------------------------------- AI 研究员
// 对照 monitor/research/engine.py 的 Task / Step。

export type TaskStatus = 'queued' | 'scheduled' | 'running' | 'waiting_human' | 'done' | 'failed' | 'cancelled';
export type StepStatus = 'pending' | 'running' | 'retrying' | 'waiting' | 'done' | 'failed' | 'skipped' | 'cancelled';
export type StepId = 'collect' | 'verify' | 'assess' | 'write' | 'gate' | 'publish';
export type Verdict = 'confirmed' | 'likely' | 'unverified' | 'conflicting' | 'false';

export interface StepError {
  code: string;
  message: string;
  retryable: boolean;
  hint: string;
  raw: string;
}

export interface RelatedItem {
  uid: string;
  kind: Kind;
  source: string;
  text: string;
  url?: string;
  published: number;
  hits: string[];
}

export interface VerifyOutput {
  verdict: Verdict;
  confidence: number;
  primary_sources: string[];
  conflicts: string[];
  open_questions: string[];
}

export interface AssessOutput {
  direction: '利多' | '利空' | '中性' | '不确定';
  assets: string[];
  magnitude: '高' | '中' | '低';
  horizon: string;
  priority: 'P0' | 'P1' | 'P2';
  risk: string;
}

export interface Step {
  id: StepId;
  agent: string;
  label: string;
  status: StepStatus;
  started: number | null;
  finished: number | null;
  attempts: number;
  text: string;
  // 每一步的结构化结果形状不同，用到时再按 step.id 收窄
  output: Record<string, unknown> | null;
  retry_at: number | null;
  error: StepError | null;
}

export interface HumanOption {
  id: 'push' | 'archive' | 'recheck';
  label: string;
  style: 'primary' | 'secondary' | 'danger';
  hint: string;
}

export interface HumanRequest {
  id: string;
  kind: 'low_confidence' | 'high_priority';
  title: string;
  question: string;
  points: string[];
  options: HumanOption[];
  asked: number;
  deadline: number;
  default: 'archive';
  brief: string;
  editable?: boolean;
}

export interface TaskLog {
  ts: number;
  step: StepId | null;
  level: 'info' | 'error' | 'retry' | 'human';
  msg: string;
  round?: number; // 第几轮（重新核查会开始新一轮）
}

export interface Task {
  id: string;
  title: string;
  item: Item;
  reason: string;
  mode: 'claude' | 'mock';
  status: TaskStatus;
  created: number;
  updated: number;
  started: number | null;
  finished: number | null;
  steps: Step[];
  logs: TaskLog[];
  human: HumanRequest | null;
  error: (StepError & { step: StepId | null; skippable: boolean }) | null;
  result: { outcome: 'pushed' | 'archived'; channel: string; brief: string; by: string } | null;
  usage: { input: number; output: number; cost: number };
  resume_from: number;
  not_before: number | null;
  rechecks: number;
  rev: number;
}

export interface ResearchInfo {
  mode: 'claude' | 'mock';
  model: string;
  max_concurrent: number;
  approval: { min_confidence: number; require_for_priority: string[]; timeout_minutes: number };
  telegram: boolean;
}

export interface Scenario {
  id: string;
  label: string;
  desc: string;
}

export interface ResearchSnapshot {
  seq: number;
  now: number;
  info: ResearchInfo;
  tasks: Task[];
  scenarios: Scenario[];
}

export type ResearchAction = 'push' | 'archive' | 'recheck' | 'retry' | 'skip' | 'cancel' | 'undo';
