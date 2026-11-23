// localStorage 在隐私模式或被禁用时会抛异常，所以读写都包一层 try。
// 键名沿用旧页面的 "mx." 前缀，旧版保存的提醒设置升级后还在。
export const storage = {
  get(key: string, fallback: string): string {
    try {
      const v = localStorage.getItem('mx.' + key);
      return v === null ? fallback : v;
    } catch {
      return fallback;
    }
  },
  set(key: string, value: string): void {
    try {
      localStorage.setItem('mx.' + key, value);
    } catch {
      /* 存不了就算了，页面照常工作 */
    }
  },
};
