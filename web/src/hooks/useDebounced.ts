import { useEffect, useState } from 'react';

/** 输入停止 ms 毫秒后才更新的值。用于搜索框，避免每敲一个字就请求一次。 */
export function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t); // value 又变了：取消上一个定时器
  }, [value, ms]);
  return v;
}
