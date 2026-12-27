/* 轻量 toast：替代原生 alert，供删除、恢复、归档与复制等异步结果反馈 */
(function () {
  'use strict';

  function host() {
    var el = document.getElementById('toast-host');
    if (!el) {
      el = document.createElement('div');
      el.id = 'toast-host';
      el.className = 'toast-host';
      el.setAttribute('aria-live', 'polite');
      document.body.appendChild(el);
    }
    return el;
  }

  // 页面加载即建宿主：遮罩打开时 ui.js 按 #toast-host 设 inert，若等到第一次
  // toast 才创建，弹窗开着期间新弹的提示会成为背景里唯一的可聚焦孤岛。
  host();

  window.toast = function (message, type) {
    type = type || 'info';
    var item = document.createElement('div');
    item.className = 'toast ' + type;
    item.setAttribute('role', 'status');

    var text = document.createElement('span');
    text.className = 'toast-msg';
    text.textContent = message;
    item.appendChild(text);

    var close = document.createElement('button');
    close.type = 'button';
    close.className = 'toast-close';
    close.textContent = '×';
    close.setAttribute('aria-label', '关闭提示');
    item.appendChild(close);

    var timer = null;
    function dismiss() {
      if (timer) clearTimeout(timer);
      item.classList.add('out');
      setTimeout(function () { item.remove(); }, 220);
    }
    close.addEventListener('click', dismiss);
    host().appendChild(item);
    timer = setTimeout(dismiss, type === 'error' ? 6000 : 3200);
    return item;
  };
})();
