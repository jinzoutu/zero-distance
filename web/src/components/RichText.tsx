import type { ReactNode } from 'react';

// 旧页面用字符串拼 HTML，再塞进 innerHTML，所以要自己手写 esc() 防 XSS。
// React 里我们直接返回元素数组：文本永远被当作文本渲染，天然不会被注入脚本。

const URL_RE = /(https?:\/\/[^\s<>"']+)/g;
const CASH_RE = /(^|[^\w])(\$[A-Za-z][A-Za-z0-9]{1,9})\b/g;

/** 把一段纯文本里命中高亮正则的部分包成 <mark>。 */
function marked(text: string, re: RegExp | null, keyBase: string): ReactNode[] {
  if (!re) return [text];
  // split 配合带括号的正则：奇数下标就是命中的部分
  return text.split(re).map((part, i) => (i % 2 === 1 ? <mark key={keyBase + i}>{part}</mark> : part));
}

/** 一段非链接文本：先找 $BTC 这种币种代号，再做关键词高亮。 */
function plain(text: string, re: RegExp | null, keyBase: string): ReactNode[] {
  const out: ReactNode[] = [];
  let last = 0;
  for (const m of text.matchAll(CASH_RE)) {
    const start = m.index! + m[1].length;
    out.push(...marked(text.slice(last, start), re, `${keyBase}p${start}-`));
    out.push(
      <span className="cash" key={`${keyBase}c${start}`}>
        {marked(m[2], re, `${keyBase}c${start}-`)}
      </span>,
    );
    last = start + m[2].length;
  }
  out.push(...marked(text.slice(last), re, `${keyBase}t-`));
  return out;
}

export function RichText({ text, highlight }: { text: string; highlight: RegExp | null }) {
  const parts = String(text).split(URL_RE);
  return (
    <>
      {parts.map((part, i) => {
        if (i % 2 === 1) {
          const shown = part.replace(/^https?:\/\/(www\.)?/, '');
          return (
            <a key={i} href={part} target="_blank" rel="noopener noreferrer">
              {shown.length > 48 ? shown.slice(0, 48) + '…' : shown}
            </a>
          );
        }
        return plain(part, highlight, `${i}-`);
      })}
    </>
  );
}
