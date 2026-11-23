import { useCallback, useRef, useState } from 'react';

/**
 * 读屏播报。两个隐藏的 live region：
 * - polite：等读屏念完当前内容再念（任务完成、失败）
 * - assertive：打断当前朗读（需要你确认 —— 有倒计时，不能等）
 * 流式文本绝不进这里：每秒几十个字会把读屏淹没。
 */
export function useAnnouncer() {
  const [polite, setPolite] = useState('');
  const [assertive, setAssertive] = useState('');
  const n = useRef(0);
  const announce = useCallback((msg: string, urgent = false) => {
    // 同一句话连续出现两次时，读屏不会重念；加一个不可见的变化让它重念
    const text = msg + '​'.repeat(n.current++ % 2);
    (urgent ? setAssertive : setPolite)(text);
  }, []);
  return { polite, assertive, announce };
}
