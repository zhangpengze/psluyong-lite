/* 录用记录页交互层：行菜单、筛选折叠、Esc、事件委托与筛选提交反馈。
 *
 * 数据层（详情面板渲染、删除/恢复、滚动位置保持）在 records-detail.js，
 * 通过 window.RecordsDetail 调用。全部行为走事件委托 + data-* 属性，
 * 模板里不再有 onclick 字符串拼接，之后加 CSP 时这页不用改。
 */
(function () {
  'use strict';

  var root = document.getElementById('records-root');
  if (!root) return;
  var D = window.RecordsDetail || {};
  var unassigned = root.querySelector('[name=unassigned]');
  var partner = document.getElementById('f-partner');
  if (unassigned && partner) {
    unassigned.addEventListener('change', function () {
      partner.disabled = unassigned.checked;
      if (unassigned.checked) partner.value = '';
      if (unassigned.form.requestSubmit) unassigned.form.requestSubmit();
      else unassigned.form.submit();
    });
  }

  root.querySelectorAll('[data-quick-filter]').forEach(function (box) {
    box.addEventListener('change', function () {
      if (box.form.requestSubmit) box.form.requestSubmit();
      else box.form.submit();
    });
  });
  var start = document.getElementById('f-start');
  var end = document.getElementById('f-end');
  var dateError = document.getElementById('filter-date-error');
  function clearDateError() {
    if (dateError) {
      dateError.textContent = '';
      dateError.hidden = true;
    }
  }
  function syncDates() {
    // 浏览器原生的 min/max 只写了一半理由（“值必须为…”），和总览页的中文
    // 提示也不一致。两个日期在加载后保持独立，提交时由下面统一解释负区间。
    [start, end].forEach(function (el) {
      if (!el) return;
      el.removeAttribute('min');
      el.removeAttribute('max');
    });
    clearDateError();
  }
  if (start) start.addEventListener('input', syncDates);
  if (end) end.addEventListener('input', syncDates);
  syncDates();

  /* ---------- 筛选栏折叠（仅窄屏可见） ---------- */
  // 手机上五个筛选控件换行后把首屏吃掉四成。默认收起，点开才展开。
  // 用 .expanded 类而不是 hidden 属性：CSS 里 .filter-collapsible:not(.expanded) .filter-bar
  // 直接 display:none，桌面端完全没有这个类，样式也不受影响。
  var collapsible = document.querySelector('.filter-collapsible');
  var toggleBtn = null;
  if (collapsible) {
    toggleBtn = collapsible.querySelector('.filter-toggle');
    if (toggleBtn) {
      toggleBtn.addEventListener('click', function () {
        var open = collapsible.classList.toggle('expanded');
        toggleBtn.setAttribute('aria-expanded', open ? 'true' : 'false');
        if (open) {
          // 展开后把焦点送到第一个筛选项，键盘用户不用再 Tab 好几下
          var first = collapsible.querySelector('.filter-bar input, .filter-bar select');
          if (first) first.focus();
        }
      });
    }
  }

  /* 校验失败 / 反区间时把折叠的筛选栏展开，否则错误提示藏在 display:none 里，
     用户只看到「点了筛选没反应」。collapsible 与 toggleBtn 都可能不存在
     （桌面端没有折叠开关），必须判空后再用。 */
  function revealFilters() {
    if (collapsible) collapsible.classList.add('expanded');
    if (toggleBtn) toggleBtn.setAttribute('aria-expanded', 'true');
  }

  /* ---------- 行尾 ⋯ 菜单 ---------- */
  // 逐行删除按钮收进菜单：同时只开一个，点外部/Esc 关闭，关闭后焦点还给触发按钮
  function closeMenus(except) {
    document.querySelectorAll('.row-menu-pop').forEach(function (pop) {
      if (pop === except) return;
      pop.hidden = true;
      var btn = pop.closest('.row-menu') && pop.closest('.row-menu').querySelector('[data-menu-toggle]');
      if (btn) btn.setAttribute('aria-expanded', 'false');
    });
  }

  /* ---------- 事件委托 ---------- */
  document.addEventListener('click', function (e) {
    var menuBtn = e.target.closest('[data-menu-toggle]');
    if (menuBtn) {
      e.stopPropagation();
      var pop = menuBtn.parentElement.querySelector('.row-menu-pop');
      var willOpen = pop.hidden;
      closeMenus(willOpen ? pop : null);
      pop.hidden = !willOpen;
      menuBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
      if (willOpen) {
        var first = pop.querySelector('button');
        if (first) first.focus({preventScroll:true});
      }
      return;
    }
    // 点菜单外部任意处 → 收起所有菜单（但点菜单内的按钮要先让它的处理跑完）
    if (!e.target.closest('.row-menu-pop')) closeMenus(null);

    var toggle = e.target.closest('[data-toggle-detail]');
    if (toggle) {
      e.stopPropagation();
      var owner = toggle.closest('tr.row-click');
      if (owner) D.toggleDetail(owner);
      return;
    }

    var delBtn = e.target.closest('[data-delete]');
    if (delBtn) {
      e.stopPropagation();
      delBtn.closest('.row-menu').querySelector('[data-menu-toggle]').focus({preventScroll:true});
      closeMenus(null);
      D.delRecord(delBtn.getAttribute('data-delete'), delBtn);
      return;
    }

    var restoreBtn = e.target.closest('[data-restore]');
    if (restoreBtn) {
      e.stopPropagation();
      D.restoreRecord(restoreBtn.getAttribute('data-restore'), restoreBtn);
      return;
    }

    var row = e.target.closest('tr.row-click');
    if (row && !e.target.closest('button, a, [data-full]')) {
      D.toggleDetail(row);
    }
  });

  /* ---------- 键盘：Esc 收起详情 ---------- */
  // modal / lightbox 的 Esc 由 ui.js 处理。这里只管详情行：
  // 之前 Esc 只在点过「收起」后才生效——因为没监听，只能再点一次按钮。
  // 收起后把焦点还给触发行的展开按钮，键盘用户不丢位置。
  document.addEventListener('keydown', function (e) {
    if (document.querySelector('dialog[open]')) return;
    if (e.key === 'Escape' || e.key === 'Esc') {
      // 菜单开着时 Esc 只收菜单，不顺手收详情行
      if (!e.defaultPrevented && document.querySelector('.row-menu-pop:not([hidden])')) {
        e.preventDefault();
        var trigger = document.querySelector('[data-menu-toggle][aria-expanded="true"]');
        closeMenus(null);
        trigger?.focus({preventScroll:true});
        return;
      }
    }
    if (e.key !== 'Escape' && e.key !== 'Esc') return;
    // 同一个按键只能关一层。ui.js 关掉弹窗/灯箱时会 preventDefault，
    // 这里据此认输即可 —— 不要再去查 DOM 里的 .modal.open：那时弹窗已经
    // 被同步关掉了，查不到，守卫会失效，导致一次 Esc 把详情行也收掉。
    if (e.defaultPrevented) return;
    // 第三层保险：万一将来某个页面的遮罩不是用 ui.js 管理、也不 preventDefault
    if (document.querySelector('.modal.open, .lightbox.open')) return;
    var openRow = document.querySelector('tr.row-click.open');
    if (!openRow) return;
    e.preventDefault();
    var btn = openRow.querySelector('[data-toggle-detail]');
    D.closeAllDetails();
    if (btn) btn.focus();
  });

  /* ---------- 筛选提交反馈 ---------- */
  var form = document.getElementById('filter-form');
  if (form) {
    form.addEventListener('invalid', function () {
      revealFilters();
    }, true);
    window.addEventListener('pageshow', function () {
      syncDates();
      // 后退/前进恢复页面时按钮可能还停在「筛选中…」的禁用态。
      // partner / unassigned / submit 都是可选元素，缺一个不该让整段恢复失效。
      if (partner && unassigned) partner.disabled = unassigned.checked;
      var submit = document.getElementById('filter-submit');
      if (submit) {
        submit.disabled = false;
        submit.removeAttribute('aria-busy');
        submit.textContent = '筛选';
      }
    });
    form.addEventListener('submit', function (event) {
      // 提交前即时提示；服务端仍会兜底，防止浏览器原生校验或刷新状态下
      // 页面悄悄把反区间自动对调。
      if (start && end && start.value && end.value && start.value > end.value) {
        event.preventDefault();
        revealFilters();
        if (dateError) {
          dateError.textContent = '开始日期不能晚于结束日期';
          dateError.hidden = false;
        }
        start.focus();
        return;
      }
      var btn = document.getElementById('filter-submit');
      if (!btn) return;
      btn.disabled = true;
      btn.setAttribute('aria-busy', 'true');
      btn.innerHTML = '';
      var spinner = document.createElement('span');
      spinner.className = 'spinner';
      btn.appendChild(spinner);
      btn.appendChild(document.createTextNode('筛选中…'));
    });
  }
})();
