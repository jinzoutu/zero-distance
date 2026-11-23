import { notifySupported } from '../lib/alerts';

interface Props {
  keywordsText: string;
  onKeywordsText: (s: string) => void;
  sound: boolean;
  onSound: (v: boolean) => void;
  exchangeAlert: boolean;
  onExchangeAlert: (v: boolean) => void;
  notify: boolean;
  onNotify: (v: boolean) => void;
}

export function AlertPanel(p: Props) {
  const canNotify = notifySupported();

  async function toggleNotify(checked: boolean) {
    if (checked && Notification.permission !== 'granted') {
      const perm = await Notification.requestPermission();
      if (perm !== 'granted') return p.onNotify(false);
    }
    p.onNotify(checked);
  }

  return (
    <section className="panel" id="alertPanel" aria-label="提醒设置">
      <h3>提醒设置</h3>
      <textarea
        aria-label="提醒关键词"
        placeholder="提醒关键词，用逗号或换行分隔，例如：binance will list, upbit, 上线, hack, SOL"
        value={p.keywordsText}
        onChange={(e) => p.onKeywordsText(e.target.value)}
      />
      <p className="hint">命中关键词的消息会高亮显示，并按下面的方式提醒。设置只保存在这台设备的浏览器里。</p>
      <label>
        <input type="checkbox" checked={p.sound} onChange={(e) => p.onSound(e.target.checked)} /> 声音提醒
      </label>
      <label>
        <input type="checkbox" checked={p.exchangeAlert} onChange={(e) => p.onExchangeAlert(e.target.checked)} />{' '}
        交易所公告（上币/下架）也提醒
      </label>
      <label>
        <input
          type="checkbox"
          disabled={!canNotify}
          checked={canNotify && p.notify}
          onChange={(e) => toggleNotify(e.target.checked)}
        />{' '}
        桌面通知
      </label>
      {!canNotify && <p className="hint">桌面通知需要 HTTPS 访问（见 README）。声音提醒不受影响。</p>}
    </section>
  );
}
