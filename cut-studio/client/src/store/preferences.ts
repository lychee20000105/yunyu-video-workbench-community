import { scope } from './scope';

function access(name: string, value?: string | null): string | null {
  const key = scope.id && scope.id !== 'default' ? 'ws:' + scope.id + ':' + name : name;
  if (!scope.active) return null;
  try {
    const desktop = window.yunyuDesktop;
    if (desktop?.preference) {
      const result = desktop.preference(key, value);
      if (result.error) throw new Error(result.error);
      if (value !== undefined) {
        localStorage.removeItem(key);
        return result.value;
      }
      if (result.value !== null) return result.value;
      const legacy = localStorage.getItem(key);
      if (legacy !== null) access(name, legacy);
      return legacy;
    }
    if (value === null) localStorage.removeItem(key);
    else if (value !== undefined) localStorage.setItem(key, value);
    return localStorage.getItem(key);
  } catch (err) {
    setTimeout(() => window.dispatchEvent(new CustomEvent('studio-storage-error',
      { detail: '偏好或分拣草稿读写失败，请检查存储空间。' + String(err) })), 0);
    return null;
  }
}

export const preferences = {
  getItem: (key: string) => access(key),
  setItem: (key: string, value: string) => access(key, value),
  removeItem: (key: string) => access(key, null),
};
