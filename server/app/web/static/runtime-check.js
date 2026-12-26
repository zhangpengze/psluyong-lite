// 开发态运行身份看门狗：页面已经加载后，后台源码或服务进程发生变化会留下
// 混合版本。这里只提示和刷新页面，绝不热替换后台已加载的 Python 模块。
(() => {
  if (document.documentElement.dataset.runtimeWatch === '0') return;
  const initialFingerprint = document.querySelector('meta[name="runtime-fingerprint"]')?.content || '';
  const initialStarted = document.querySelector('meta[name="runtime-started"]')?.content || '';
  const banner = document.getElementById('runtime-stale');
  const message = banner?.querySelector('[data-runtime-message]');
  if (!banner || !message) return;
  let showing = false;
  function show(text) {
    message.textContent = text;
    banner.hidden = false;
    showing = true;
  }
  async function check() {
    try {
      // 轻量存活接口只带运行身份，不触发就绪探针的数据库写测试。
      const response = await fetch('/health', {cache: 'no-store'});
      const body = await response.json();
      const next = body.runtime || {};
      const changed = next.fingerprint && next.fingerprint !== initialFingerprint;
      const restarted = next.started_at && next.started_at !== initialStarted;
      if (!next.source_changed && !changed && !restarted) {
        if (showing) {
          banner.hidden = true;
          showing = false;
        }
        return;
      }
      show(next.source_changed || changed
        ? '代码已更新，请重新启动开发服务并刷新页面。'
        : '后台服务已重启，当前页面已过期，请刷新。');
    } catch (_) {
      // 服务不可用时不要把旧页面误报成正常；但也不覆盖页面已有错误提示。
    }
  }
  banner.querySelector('[data-runtime-reload]')?.addEventListener('click', () => location.reload());
  setInterval(check, 15000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) check(); });
  window.addEventListener('focus', check);
})();
