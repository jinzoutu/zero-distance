import type { ReactNode } from 'react';
import type { IconName } from '../lib/research';

// 状态图标。全部 aria-hidden：状态一定同时有文字，图标只是视觉辅助（色盲 / 读屏都不依赖它）。
const PATHS: Record<IconName, ReactNode> = {
  spinner: <path d="M8 1.5a6.5 6.5 0 1 1-6.5 6.5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />,
  check: <path d="M3.5 8.5l3 3 6-7" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />,
  x: <path d="M4.5 4.5l7 7m0-7l-7 7" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />,
  hand: (
    <path
      d="M5.5 8V3.5a1 1 0 0 1 2 0V7.5m0-4.5V2.5a1 1 0 0 1 2 0V7.5m0-4a1 1 0 0 1 2 0v4m0-2a1 1 0 0 1 2 0V10a5 5 0 0 1-5 5h-.5a4 4 0 0 1-3.4-1.9L2.8 10a1 1 0 0 1 1.6-1.2L5.5 10"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  ),
  clock: (
    <>
      <circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeWidth="1.6" />
      <path d="M8 4.5V8l2.5 1.5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
    </>
  ),
  skip: <path d="M3 4l5 4-5 4zM9 4l5 4-5 4" fill="currentColor" opacity=".8" />,
  dot: <circle cx="8" cy="8" r="3" fill="currentColor" />,
  retry: (
    <path
      d="M13 8a5 5 0 1 1-1.5-3.6M13 2.5v2.8h-2.8"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  ),
  slash: (
    <>
      <circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" strokeWidth="1.6" />
      <path d="M4 12l8-8" stroke="currentColor" strokeWidth="1.6" />
    </>
  ),
  pause: <path d="M5 3.5v9M11 3.5v9" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />,
};

export function Icon({ name, className = '' }: { name: IconName; className?: string }) {
  return (
    <svg className={`ic ic-${name} ${className}`} viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">
      {PATHS[name]}
    </svg>
  );
}
