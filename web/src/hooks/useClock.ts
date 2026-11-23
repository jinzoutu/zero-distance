import { useEffect, useState } from 'react';

/**
 * 每秒跳一次的时钟（秒），只在 active 时运行；skew 用来换算成服务器时间。
 * 和 useNow（5 秒、全局共享）分开：倒计时和计时器需要秒级精度，但只在有任务在跑时才需要。
 */
export function useClock(active: boolean, skew = 0): number {
  const [now, setNow] = useState(() => Date.now() / 1000);
  useEffect(() => {
    if (!active) return;
    setNow(Date.now() / 1000);
    const t = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => clearInterval(t);
  }, [active]);
  return now + skew;
}
