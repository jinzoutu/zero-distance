import { useNow } from '../hooks/useNow';
import { ago, sourceLabel } from '../lib/format';
import type { Status } from '../types';

export function SourcePanel({ status, error }: { status: Status | null; error: string }) {
  const now = useNow();
  return (
    <section className="panel" id="srcPanel" aria-label="数据源状态">
      <h3>数据源状态</h3>
      {error && <p className="hint" style={{ color: 'var(--danger)' }}>状态获取失败：{error}</p>}
      {!status && !error && <p className="hint">加载中…</p>}
      {status && (
        <div className="srcs">
          {status.sources.length === 0 && <div className="hint">没有数据源</div>}
          {status.sources.map((x) => {
            const good = !!x.last_ok && !x.error;
            return (
              <SourceRow key={x.name} good={good} error={x.error} name={sourceLabel(x.name)}
                meta={x.last_ok ? `${ago(x.last_ok, now)}更新` : '等待中'} />
            );
          })}
        </div>
      )}
    </section>
  );
}

// 一个数据源可能对应两行（状态 + 错误原因）。用 <>…</>（Fragment）包起来，不额外产生 DOM 节点，
// 两行都直接放进父级的 grid 里。
function SourceRow({ good, error, name, meta }: { good: boolean; error: string; name: string; meta: string }) {
  return (
    <>
      <div className={'src ' + (good ? 'ok' : error ? 'err' : '')}>
        <span className="dot" aria-hidden="true" />
        <span className="nm">{name}</span>
        <span className="meta">{meta}</span>
      </div>
      {error && <div className="src-err">{error}</div>}
    </>
  );
}
