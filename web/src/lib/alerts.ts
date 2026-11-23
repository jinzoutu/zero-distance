import type { Item } from '../types';

// 声音用 Web Audio 现场合成，不需要音频文件。交易所公告用三连音，更急促。
let audioCtx: AudioContext | undefined;

export function beep(urgent: boolean) {
  try {
    const Ctx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    audioCtx = audioCtx || new Ctx();
    const notes = urgent ? [880, 1175, 1568] : [988, 1319];
    notes.forEach((f, i) => {
      const o = audioCtx!.createOscillator();
      const g = audioCtx!.createGain();
      o.type = 'sine';
      o.frequency.value = f;
      const t = audioCtx!.currentTime + i * 0.13;
      g.gain.setValueAtTime(0.0001, t);
      g.gain.exponentialRampToValueAtTime(0.25, t + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, t + 0.12);
      o.connect(g).connect(audioCtx!.destination);
      o.start(t);
      o.stop(t + 0.13);
    });
  } catch {
    /* 浏览器不支持就静默 */
  }
}

/** 桌面通知需要 HTTPS（或 localhost），否则浏览器不给权限。 */
export const notifySupported = () => 'Notification' in window && window.isSecureContext;

export function showNotification(it: Item, keywordHit: boolean) {
  if (!notifySupported() || Notification.permission !== 'granted' || !document.hidden) return;
  try {
    const n = new Notification(`${keywordHit ? '🔔 ' : ''}${it.source}`, { body: it.text.slice(0, 180), tag: it.uid });
    n.onclick = () => {
      window.focus();
      n.close();
    };
  } catch {
    /* 部分手机浏览器只允许在 Service Worker 里发通知 */
  }
}
