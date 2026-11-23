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
