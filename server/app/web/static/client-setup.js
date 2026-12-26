/* 客户端接入页：复制地址/密钥/整段接入信息 + 密钥显隐。 */
(function () {
  'use strict';
  const root = document.querySelector('.client-setup-send');
  const masked = document.getElementById('client-key-masked');
  const toggle = document.getElementById('toggle-key');
  if (!masked || !toggle) return;

  const key = root ? root.dataset.apiKey : '';
  const url = root ? root.dataset.serverUrl : '';
  const note = root ? root.dataset.note : '';
  const maskedText = masked.textContent;

  function fallbackCopy(text) {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.readOnly = true;
    ta.style.cssText = 'position:fixed;top:-9999px';
    document.body.appendChild(ta);
    try {
      ta.select();
      if (!document.execCommand('copy')) throw Error();
    } finally {
      ta.remove();
    }
  }

  async function copy(text, label) {
    if (!text) { toast('还没有可复制的内容，请先保存服务器地址', 'error'); return; }
    try {
      if (!navigator.clipboard || !window.isSecureContext) fallbackCopy(text);
      else await navigator.clipboard.writeText(text).catch(() => fallbackCopy(text));
      toast(label + '已复制', 'success');
    } catch {
      const preview = document.getElementById('client-setup-text');
      if (preview) {
        const selection = window.getSelection();
        selection.selectAllChildren(preview);
      }
      toast('复制失败，请手动复制已选中的内容', 'error');
    }
  }

  const bind = (id, text, label) => {
    const btn = document.getElementById(id);
    if (btn) btn.addEventListener('click', () => copy(text(), label));
  };
  bind('copy-connect-all', () => {
    const lines = ['服务器地址：' + url, '连接密钥：' + key];
    if (note) lines.push('备注：' + note);
    return lines.join('\n');
  }, '接入信息');
  bind('copy-connect-url', () => url, '服务器地址');
  bind('copy-connect-key', () => key, '连接密钥');

  toggle.addEventListener('click', () => {
    const showing = toggle.getAttribute('aria-pressed') === 'true';
    masked.textContent = showing ? maskedText : key;
    toggle.setAttribute('aria-pressed', String(!showing));
    toggle.textContent = showing ? '显示' : '隐藏';
  });
})();
