/* 轻量 toast：替代原生 alert，供删除/恢复/重推/复制等异步结果反馈 */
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
