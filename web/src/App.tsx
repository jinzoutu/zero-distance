import { useCallback, useRef, useState } from 'react';
import { FeedView } from './components/FeedView';
import { useAnnouncer } from './hooks/useAnnouncer';
import { useHashRoute } from './hooks/useHashRoute';
import { useResearch, type Transition } from './hooks/useResearch';
import { agentOf } from './lib/research';
import { ResearchView } from './research/ResearchView';
import { LiveBadge } from './components/LiveBadge';

/**
 * 外壳：两个视图（资讯流 / AI 研究员）+ 全局的读屏播报区和提示条。
 * useResearch 放在这一层而不是 ResearchView 里：在资讯流页面时，导航上的「待你处理」数字也要实时更新。
 */
export function App() {
  const { route, navigate } = useHashRoute();
  const { polite, assertive, announce } = useAnnouncer();
  const [toastMsg, setToastMsg] = useState('');
  const toastTimer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const toast = useCallback((msg: string) => {
    setToastMsg(msg);
    clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToastMsg(''), 4000);
  }, []);

  // 只播报状态转换，不播报流式文本
  const onTransition: Transition = (prev, t) => {
    const name = `「${t.title.slice(0, 24)}」`;
    if (!prev) return announce(`新研究任务${name}`);
    if (t.status === 'waiting_human') announce(`研究任务${name}需要你确认：${t.human?.title ?? ''}`, true);
    else if (t.status === 'failed') announce(`研究任务${name}失败：${agentOf(t, t.error?.step ?? null)}${t.error?.message ?? ''}`);
    else if (t.status === 'done') announce(`研究任务${name}完成，${t.result?.outcome === 'pushed' ? '已推送' : '已存档'}`);
  };
  const research = useResearch(onTransition);
  const waiting = research.list.filter((t) => t.status === 'waiting_human').length;

  const nav = (
    <nav className="topnav" aria-label="视图">
      <a href="#/" aria-current={route.view === 'feed' ? 'page' : undefined}>
        资讯流
      </a>
      <a href="#/research" aria-current={route.view === 'research' ? 'page' : undefined}>
        AI 研究员
        {waiting > 0 && (
          <span className="badge" aria-label={`，${waiting} 个待你处理`}>
            {waiting}
          </span>
        )}
      </a>
    </nav>
  );

  return (
    <>
      {route.view === 'feed' ? (
        <FeedView nav={nav} research={research} navigate={navigate} toast={toast} />
      ) : (
        <>
          <header>
            <div className="wrap wide">
              <div className="bar">
                {nav}
                <LiveBadge live={research.conn} />
              </div>
            </div>
          </header>
          <main className="wrap wide rs-main">
            <ResearchView research={research} taskId={route.taskId} navigate={navigate} toast={toast} />
          </main>
        </>
      )}
      <div className="sr-only" aria-live="polite" aria-atomic="true">
        {polite}
      </div>
      <div className="sr-only" aria-live="assertive" aria-atomic="true">
        {assertive}
      </div>
      <div className={'toast' + (toastMsg ? ' show' : '')} role="status" aria-live="polite">
        {toastMsg}
      </div>
    </>
  );
}
