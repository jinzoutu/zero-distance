import { useLayoutEffect, useRef } from 'react';

/**
 * 永远指向"最新一次渲染"的值的 ref。
 * 用在长期存在的回调里（SSE、定时器、IntersectionObserver），
 * 让它们读到最新的筛选条件和设置，又不必因为设置变了就断开重连。
 */
export function useLatest<T>(value: T) {
  const ref = useRef(value);
  useLayoutEffect(() => {
    ref.current = value;
  });
  return ref;
}
