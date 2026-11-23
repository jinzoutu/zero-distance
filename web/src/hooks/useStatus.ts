import { useCallback, useEffect, useState } from 'react';
import { fetchStatus } from '../api';
import type { Status } from '../types';

/** 每 30 秒拉一次 /api/status（数据源健康 + 今日条数）。 */
export function useStatus(pollMs = 30000) {
  const [status, setStatus] = useState<Status | null>(null);
  const [error, setError] = useState('');

  const refresh = useCallback(async () => {
    try {
      setStatus(await fetchStatus());
      setError('');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, pollMs);
    return () => clearInterval(t);
  }, [refresh, pollMs]);

  return { status, error, refresh };
}
