// A renderer document is bound to exactly one workspace. A fresh document
// starts a fresh epoch even on A -> B -> A (including media and pending IPC).
const lifetime = new AbortController();
const writes = new Set<Promise<unknown>>();
const flushers = new Set<() => Promise<void>>();
const epoch = crypto.randomUUID();
let workspace = '';
let active = true;
export const scope = {
  get id() { return workspace; },
  get epoch() { return epoch; },
  get signal() { return lifetime.signal; },
  get active() { return active; },
  bind(id: string) {
    if (!active || (workspace && workspace !== id)) throw Error('客户空间已切换');
    if (!/^[A-Za-z0-9_-]{1,128}$/.test(id)) throw Error('客户标识无效');
    if (workspace) return;
    if (window.yunyuDesktop && !window.yunyuDesktop.bindWorkspace(id, epoch)) throw Error('桌面未能绑定客户');
    workspace = id;
    sessionStorage.setItem('yunyu-current', id);
  },
  scopedUrl(url: URL) {
    if (workspace && !url.searchParams.has('workspace_id')) {
      url.searchParams.set('workspace_id', workspace);
      url.searchParams.set('workspace_epoch', epoch);
      url.searchParams.set('contract', '2.1');
    }
    return url.href;
  },
  track<T>(promise: Promise<T>) {
    writes.add(promise);
    const done = () => writes.delete(promise);
    void promise.then(done, done);
    return promise;
  },
  beforeLeave(fn: () => Promise<void>) {
    flushers.add(fn);
    return () => { flushers.delete(fn); };
  },
  async flush() {
    for (const flush of flushers) await flush();
    while (writes.size) await Promise.all(writes);
  },
  async switchTo(id: string) {
    if (!active || id === workspace) return;
    const started = Date.now();
    await this.flush();
    if (!active) return;
    sessionStorage.setItem('yunyu-current', id);
    sessionStorage.setItem('yunyu-switched', String(started));
    active = false;
    lifetime.abort();
    document.querySelectorAll('audio,video').forEach(el => {
      if (el instanceof HTMLMediaElement) { el.pause(); el.removeAttribute('src'); el.load(); }
    });
    document.body.inert = true;
    document.body.style.visibility = 'hidden';
    window.location.reload();
  },
};
export function stamp(name: string, start: number) {
  requestAnimationFrame(() => requestAnimationFrame(() => {
    if (scope.active) performance.measure('yunyu.' + name, { start, end: performance.now() });
  }));
}
