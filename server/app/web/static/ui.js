/* 后台通用交互：主题切换、灯箱、确认弹窗、带超时的 fetch、按钮忙碌态。
 *
 * 为什么单独抽出来：
 *   1. 模板里的内联 <script> 和 onclick 是将来上 CSP 的唯一障碍。把这些
 *      行为集中到这里，模板只剩 data-* 属性，之后就能加 script-src 'self'。
 *   2. 之前删除确认用的是原生 confirm()，移动端会挡地址栏、样式不可控，
 *      与产品自带的 toast 风格割裂。
 */
(function () {
  'use strict';

  /* ---------- 遮罩层（灯箱 / 弹窗共用）---------- */
  var lastFocused = null;

  /* 遮罩打开时把页面主体设为 inert：Tab 与读屏都进不到背景内容；
     遮罩本身在 .shell 之外，不受影响 */
  function setBackgroundInert(on) {
    ['.shell', '.skip-link', '#runtime-stale', '#toast-host'].forEach(function (sel) {
      var el = document.querySelector(sel);
      if (!el) return;
      if (on) el.setAttribute('inert', '');
      else el.removeAttribute('inert');
    });
  }

  function openOverlay(el) {
    if (!el) return;
    lastFocused = document.activeElement;
    el.classList.add('open');
    el.setAttribute('aria-hidden', 'false');
    setBackgroundInert(true);
    document.body.style.overflow = 'hidden';
    var target = el.querySelector('[data-autofocus]') || el.querySelector('button, [href], input');
    if (target) target.focus();
  }

  function closeOverlay(el) {
    if (!el) return;
    el.classList.remove('open');
    el.setAttribute('aria-hidden', 'true');
    setBackgroundInert(false);
    document.body.style.overflow = '';
    if (lastFocused && lastFocused.focus) lastFocused.focus();
    lastFocused = null;
  }

  window.openLightbox = function (src, alt) {
    var box = document.getElementById('lightbox');
    if (!box || !src) return;
    var img = document.getElementById('lightbox-img');
    // 大图经内网加载有等待：loading 类让 CSS 画转圈，加载完（或失败）摘掉
    box.classList.add('loading');
    img.onload = function () { box.classList.remove('loading'); };
    var message = document.getElementById('lightbox-error');
    message.hidden = true;
    img.hidden = false;
    img.onerror = function () {
      box.classList.remove('loading');
      img.hidden = true;
      message.hidden = false;
    };
    img.src = src;
    img.alt = alt || '成品图';
    openOverlay(box);
  };

  window.closeLightbox = function () {
    var box = document.getElementById('lightbox');
    if (!box) return;
    closeOverlay(box);
    box.classList.remove('loading');
    var img = document.getElementById('lightbox-img');
    if (img) {
      img.onerror = null;
      img.removeAttribute('src');
    }
  };

  /* ---------- 确认弹窗（Promise 版 confirm）---------- */
  var confirmResolve = null;

  window.confirmDialog = function (opts) {
    opts = opts || {};
    var modal = document.getElementById('confirm-modal');
    if (!modal) return Promise.resolve(window.confirm(opts.message || '确认执行？'));

    // 上一个确认还没结算（弹窗开着又触发了一次，如连点两行的删除）：
    // 先按"取消"结算掉，否则它的 Promise 永久挂起、调用方永远等不到结果
    if (confirmResolve) settleConfirm(false);

    modal.querySelector('[data-modal-title]').textContent = opts.title || '请确认';
    modal.querySelector('[data-modal-message]').textContent = opts.message || '';

    var okBtn = modal.querySelector('[data-modal-ok]');
    okBtn.textContent = opts.okText || '确认';
    okBtn.className = 'btn ' + (opts.danger === false ? '' : 'danger');

    openOverlay(modal);
    // 危险操作：焦点留在模板里带 data-autofocus 的「取消」上，误按回车不会删数据。
    // 非破坏性操作（恢复等）把焦点给「确认」，少按一次 Tab。
    if (opts.danger !== false) {
      var cancelBtn = modal.querySelector('[data-modal-cancel]');
      if (cancelBtn) cancelBtn.focus();
    } else {
      okBtn.focus();
    }
    return new Promise(function (resolve) {
      confirmResolve = resolve;
    });
  };

  function settleConfirm(value) {
    var modal = document.getElementById('confirm-modal');
    closeOverlay(modal);
    if (confirmResolve) {
      var resolve = confirmResolve;
      confirmResolve = null;
      resolve(value);
    }
  }

  /* ---------- 带超时的 fetch ---------- */
  window.fetchJSON = async function (url, options, timeoutMs) {
    options = options || {};
    var controller = new AbortController();
    var timer = setTimeout(function () { controller.abort(); }, timeoutMs || 15000);
    try {
      var resp = await fetch(url, Object.assign({}, options, { signal: controller.signal }));
      var text = await resp.text();
      var data;
      try {
        data = text ? JSON.parse(text) : {};
      } catch (e) {
        throw new Error('服务器返回了非预期的内容（HTTP ' + resp.status + '）');
      }
      return { ok: resp.ok, status: resp.status, data: data };
    } catch (err) {
      if (err.name === 'AbortError') throw new Error('请求超时，请检查网络后重试');
      throw err;
    } finally {
      clearTimeout(timer);
    }
  };

  /* ---------- 按钮忙碌态 ---------- */
  window.withBusy = async function (btn, task, busyText) {
    if (!btn) return task();
    var original = btn.innerHTML;
    btn.disabled = true;
    btn.setAttribute('aria-busy', 'true');
    if (busyText) {
      btn.innerHTML = '';
      var spinner = document.createElement('span');
      spinner.className = 'spinner';
      btn.appendChild(spinner);
      btn.appendChild(document.createTextNode(busyText));
    }
    try {
      return await task();
    } finally {
      btn.disabled = false;
      btn.removeAttribute('aria-busy');
      btn.innerHTML = original;
    }
  };

  document.addEventListener('keydown', function (e) {
    if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('img[data-full]')) {
      e.preventDefault();
      e.target.click();
    }
  });

  /* ---------- 事件委托 ---------- */
  document.addEventListener('click', function (e) {
    // 缩略图 / 带 data-full 的元素 → 开灯箱
    var zoom = e.target.closest('[data-full]');
    if (zoom) {
      e.preventDefault();
      openLightbox(zoom.getAttribute('data-full'), zoom.getAttribute('data-alt') || zoom.getAttribute('alt'));
      return;
    }

    // 遮罩本身可点，内部卡片不关
    var overlay = e.target.classList && (e.target.classList.contains('lightbox') || e.target.classList.contains('modal'));
    if (overlay && !e.target.closest('.modal-card')) {
      if (e.target.id === 'confirm-modal') settleConfirm(false);
      else window.closeLightbox();
      return;
    }

    if (e.target.closest('[data-close-overlay]')) {
      e.preventDefault();
      window.closeLightbox();
      return;
    }

    if (e.target.closest('[data-modal-ok]')) {
      e.preventDefault();
      settleConfirm(true);
      return;
    }

    if (e.target.closest('[data-modal-cancel]')) {
      e.preventDefault();
      settleConfirm(false);
      return;
    }

    if (e.target.closest('#theme-toggle')) {
      e.preventDefault();
      window.cycleTheme();
    }
  });

  // 管理类表单先确认再提交；后端仍会重新校验身份、最后管理员与 CSRF。
  document.addEventListener('submit', async function (e) {
    var form = e.target.closest('form[data-confirm]');
    if (!form || form.dataset.confirmed === '1') return;
    e.preventDefault();
    var ok = await confirmDialog({
      title: form.dataset.confirm || '请确认',
      message: form.dataset.confirmMessage || '',
      okText: form.dataset.confirm || '确认',
      danger: form.dataset.confirmDanger !== 'false'
    });
    if (!ok) return;
    form.dataset.confirmed = '1';
    if (form.requestSubmit) form.requestSubmit();
    else form.submit();
  });

  // Esc：先关确认弹窗与灯箱，再交给页面自己的处理（详情行折叠）
  //
  // 【一次 Esc 只能关一层】ui.js 与 records.js 的 keydown 都挂在 document 上，
  // 同一个节点上的监听器之间 stopPropagation() 是无效的（那只拦父/子节点），
  // 必须 stopImmediatePropagation() 才能截断后续监听器。原来只调了
  // preventDefault，事件照旧传给 records.js；而 records.js 的守卫查的是
  // 「此刻 DOM 里还有没有 .modal.open」——此时弹窗已被我们同步关掉，
  // 守卫失效，详情行被同一次按键一起收起。
  // 遮罩开着时，键盘输入本来就只该给遮罩用，截断所有后续键盘处理是对的。
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    var confirmBox = document.getElementById('confirm-modal');
    if (confirmBox && confirmBox.classList.contains('open')) {
      e.preventDefault();
      e.stopImmediatePropagation();
      settleConfirm(false);
      return;
    }
    var lightbox = document.getElementById('lightbox');
    if (lightbox && lightbox.classList.contains('open')) {
      e.preventDefault();
      e.stopImmediatePropagation();
      window.closeLightbox();
    }
  });

  // Enter：弹窗里默认按「取消」结算。焦点本来就落在取消按钮上，浏览器会自然触发；
  // 这里兼的是焦点跑到卡片空白处（读屏软件移动虚拟光标等）的情形：
  // 删除是不可撤销的，「回车」绝不能碰巧等于「确认」。
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter') return;
    var confirmBox = document.getElementById('confirm-modal');
    if (!confirmBox || !confirmBox.classList.contains('open')) return;
    var okBtn = confirmBox.querySelector('[data-modal-ok]');
    // 焦点明确在「确认」上时交给按钮自己——Tab 过去再回车是用户的主动选择
    if (okBtn && document.activeElement === okBtn) return;
    e.preventDefault();
    settleConfirm(false);
  });

  // 焦点别跑出遮罩：弹窗与灯箱都做 Tab 首尾循环，够满足键盘可用
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Tab') return;
    var box = document.querySelector('.modal.open') || document.querySelector('.lightbox.open');
    if (!box) return;
    var scope = box.classList.contains('modal') ? box.querySelector('.modal-card') : box;
    if (!scope) return;
    var nodes = scope.querySelectorAll('button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])');
    if (!nodes.length) return;
    var first = nodes[0];
    var last = nodes[nodes.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  });

})();
