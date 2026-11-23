import { useEffect, useState } from 'react';
import { storage } from '../lib/storage';

/** 和 useState 一样用，但值会存进 localStorage，刷新后还在。 */
export function useStoredBool(key: string, fallback: boolean) {
  // 传函数给 useState：只在第一次渲染时读 localStorage
  const [v, setV] = useState(() => storage.get(key, fallback ? '1' : '0') === '1');
  useEffect(() => storage.set(key, v ? '1' : '0'), [key, v]);
  return [v, setV] as const;
}

export function useStoredString(key: string, fallback: string) {
  const [v, setV] = useState(() => storage.get(key, fallback));
  useEffect(() => storage.set(key, v), [key, v]);
  return [v, setV] as const;
}
