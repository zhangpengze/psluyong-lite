/* 录用记录页数据层：详情面板渲染、删除/恢复、滚动位置保持。
 *
 * 与 records.js 的分工：这里只管"取数 → 改数据 → 重建 DOM"；
 * 事件委托与页面级交互（行菜单、筛选折叠、Esc）留在 records.js。
 * 需要触达的功能挂在 window.RecordsDetail 上供 records.js 调用。
 */
(function () {
  'use strict';

  var root = document.getElementById('records-root');
  if (!root) return;

  var isAdmin = root.dataset.admin === 'true';
  var csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || '';
  var SCROLL_KEY = 'records-scroll:' + location.search;
  var wrap = root.querySelector('.records-table')?.closest('.table-wrap');

  // 每个浏览历史条目独立保存，不沿用其他日期或筛选结果的位置。
  window.addEventListener('pagehide', function () {
    if (!wrap) return;
    var row = wrap.querySelector('.row-click.open');
    history.replaceState({ ...history.state, recordView: {
      id: row?.dataset.id, y: window.scrollY, top: wrap.scrollTop, left: wrap.scrollLeft
    }}, '');
  });
  window.addEventListener('pageshow', async function (event) {
    var view = history.state?.recordView;
    if (!wrap || !view || event.persisted ||
        performance.getEntriesByType('navigation')[0]?.type !== 'back_forward') return;
    var row = view.id && wrap.querySelector('[data-id="' + CSS.escape(view.id) + '"]');
    if (row && !row.classList.contains('open')) await toggleDetail(row);
    wrap.scrollTo(view.left, view.top);
    window.scrollTo(0, view.y);
  });

  /* ---------- 小工具 ---------- */
  // 会话过期去登录时带上 next：登录后回到当前筛选/页码，而不是被丢回仪表盘
  function goLogin() {
    location.href = '/login?next=' + encodeURIComponent(location.pathname + location.search);
  }

  function fmtTime(iso) {
    if (!iso) return '-';
    var d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    var p = function (n) { return String(n).padStart(2, '0'); };
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate()) +
      ' ' + p(d.getHours()) + ':' + p(d.getMinutes()) + ':' + p(d.getSeconds());
  }

  function field(label, value, opts) {
    opts = opts || {};
    var box = document.createElement('div');
    box.className = 'detail-field';
    var k = document.createElement('div');
    k.className = 'k';
    k.textContent = label;
    var v = document.createElement('div');
    v.className = 'v' + (opts.mono ? ' mono' : '') + (opts.danger ? ' danger' : '') + (opts.warn ? ' warn' : '');
    v.textContent = value === null || value === undefined || value === '' ? '-' : String(value);
    box.appendChild(k);
    box.appendChild(v);
    return box;
  }

  function reloadKeepingScroll() {
    try {
      const recycle = root.querySelector('#recycle');
      sessionStorage.setItem(SCROLL_KEY, JSON.stringify({
        y: window.scrollY, top: wrap?.scrollTop, left: wrap?.scrollLeft,
        open: recycle?.open, trashTop: recycle?.querySelector('.table-wrap')?.scrollTop
      }));
    } catch (e) { /* 浏览器禁止存储时正常刷新 */ }
    location.reload();
  }

  // 删除/恢复后 reload 前先存滚动位置，回来时还原到原处
  window.addEventListener('load', function () {
    try {
      var saved = sessionStorage.getItem(SCROLL_KEY);
      if (!saved) return;
      sessionStorage.removeItem(SCROLL_KEY);
      var view = JSON.parse(saved);
      var recycle = root.querySelector('#recycle');
      if (recycle && view.open) {
        recycle.open = true;
        recycle.querySelector('.table-wrap')?.scrollTo(0, view.trashTop || 0);
      }
      wrap?.scrollTo(view.left || 0, view.top || 0);
      window.scrollTo(0, view.y || 0);
    } catch (e) { /* 忽略 */ }
  });

  /* ---------- 详情面板 ---------- */
  function buildDetail(d, localTime) {
    var wrap = document.createElement('div');
    wrap.className = 'detail-body';

    var grid = document.createElement('div');
    grid.className = 'detail-grid';
    grid.appendChild(field('工作日期', d.work_date));
    grid.appendChild(field('入库时间', localTime || fmtTime(d.created_at)));
    grid.appendChild(field('员工', d.employee_name));
    grid.appendChild(field('所属期刊', d.journal_name));
    grid.appendChild(field('期刊时间', d.template_name));
    grid.appendChild(field('模板文件名', d.template_id, { mono: true }));
    grid.appendChild(field('合作代理', d.partner_name));
    grid.appendChild(field('作者', d.author));
    grid.appendChild(field('标题', d.title));
    grid.appendChild(field('提交设备', d.client_machine, { mono: true }));
    grid.appendChild(field('Photoshop 版本', d.ps_version, { mono: true }));
    grid.appendChild(field('生成耗时', d.processing_ms ? (d.processing_ms / 1000).toFixed(1) + ' 秒' : '-'));
    if (d.attempts && d.attempts.length) {
      var labels = { success: '成功', failed: '失败' };
      var attempts = d.attempts.map(function (item, index) {
        var parts = [
          String(index + 1) + '. ' + fmtTime(item.started),
          labels[item.status] || item.status || '未知'
        ];
        if (item.processing_ms) parts.push((item.processing_ms / 1000).toFixed(1) + ' 秒');
        if (item.version) parts.push('版本 ' + item.version.slice(0, 12));
        return parts.join(' · ');
      }).join('\n');
      grid.appendChild(field('生成尝试（' + d.attempts.length + '）', attempts, { mono: true }));
    }
    /* 图片只展示原始文件名：to_dict() 刻意不含服务器绝对路径（与 CSV 删「图片路径」
       列同一约束，审计 B3/D1），要看图走下方「查看原图」的鉴权接口 */
    grid.appendChild(field('图片文件名', d.image_filename, { mono: true }));
    if (d.warnings && d.warnings.length) {
      grid.appendChild(field('生成告警（' + d.warnings.length + '）', d.warnings.join('；'), { warn: true }));
    }
    wrap.appendChild(grid);

    var actions = document.createElement('div');
    actions.className = 'detail-actions';

    if (d.has_image) {
      var view = document.createElement('button');
      view.type = 'button';
      view.className = 'btn ghost sm';
      view.textContent = '查看原图';
      view.addEventListener('click', function () {
        // TIFF 等浏览器不能原生解码的格式由服务端 preview=1 转 JPEG；JPEG/PNG 仍返回原字节
        openLightbox('/api/v1/records/' + d.id + '/image?preview=1', d.author + '《' + d.title + '》');
      });
      actions.appendChild(view);
    }
    if (isAdmin) {
      var del = document.createElement('button');
      del.type = 'button';
      del.className = 'btn ghost sm danger-text';
      del.textContent = '移入回收站';
      del.addEventListener('click', function () { delRecord(d.id, del); });
      actions.appendChild(del);
    }
    wrap.appendChild(actions);
    return wrap;
  }

  function closeAllDetails() {
    document.querySelectorAll('tr.detail-row').forEach(function (el) { el.remove(); });
    document.querySelectorAll('tr.row-click.open').forEach(function (el) {
      setExpanded(el, false);
    });
  }

  /* 展开状态挂在真正的按钮上：<tr> 不是可聚焦控件，aria-expanded 放它身上读屏不认 */
  function setExpanded(tr, open) {
    tr.classList.toggle('open', open);
    var btn = tr.querySelector('[data-toggle-detail]');
    if (!btn) return;
    btn.setAttribute('aria-expanded', open ? 'true' : 'false');
    var label = open ? btn.dataset.collapseLabel : btn.dataset.expandLabel;
    if (label) btn.setAttribute('aria-label', label);
  }

  async function toggleDetail(tr) {
    var next = tr.nextElementSibling;
    if (next && next.classList.contains('detail-row')) {
      next.remove();
      setExpanded(tr, false);
      return;
    }

    closeAllDetails();

    var detail = document.createElement('tr');
    detail.className = 'detail-row';
    detail.id = 'detail-' + tr.dataset.id;
    var td = document.createElement('td');
    var colCount = tr.closest('table').querySelectorAll('thead th').length;
    td.colSpan = colCount;

    var loading = document.createElement('div');
    loading.className = 'detail-loading';
    loading.setAttribute('role', 'status');
    loading.setAttribute('aria-live', 'polite');
    td.appendChild(loading);
    detail.appendChild(td);
    tr.after(detail);
    setExpanded(tr, true);
    // 先挂进文档再写文字，aria-live 才会把"加载中…"播报出去
    loading.textContent = '加载中…';

    try {
      var res = await fetchJSON('/api/v1/records/' + tr.dataset.id, {}, 12000);
      if (res.status === 401) {
        goLogin();
        return;
      }
      if (!res.data?.ok) throw new Error(res.data?.error || '加载失败');
      td.replaceChildren(buildDetail(res.data.data, tr.dataset.localTime));
    } catch (err) {
      td.replaceChildren();
      var box = document.createElement('div');
      box.className = 'detail-loading';
      box.textContent = '详情加载失败：' + (err.message || err);
      td.appendChild(box);
      toast('详情加载失败', 'error');
    }
  }

  /* ---------- 删除 / 恢复 ---------- */
  async function delRecord(id, btn) {
    var ok = await confirmDialog({
      title: '将这条记录移入回收站？',
      message: '移入回收站后，记录将从列表和统计中移除，可在保留期内恢复。',
      okText: '移入回收站',
      danger: true
    });
    if (!ok) return;

    await withBusy(btn, async function () {
      try {
        var res = await fetchJSON('/api/v1/records/' + id, {
          method: 'DELETE',
          headers: { 'X-CSRF-Token': csrf }
        }, 15000);
        if (res.status === 401) {
          goLogin();
          return;
        }
        if (res.data.ok) {
          toast('已移入回收站，可在下方恢复', 'success');
          // 留 600ms 让 toast 先被看到，再刷新（立即 reload 会把提示一起冲掉）
          setTimeout(reloadKeepingScroll, 600);
        } else {
          toast(res.data.error || '删除失败', 'error');
        }
      } catch (err) {
        toast(err.message || '删除失败', 'error');
      }
    });
  }

  async function restoreRecord(id, btn) {
    var ok = await confirmDialog({
      title: '恢复这条记录？',
      message: '恢复后将重新出现在列表与统计中。',
      okText: '恢复',
      danger: false
    });
    if (!ok) return;

    await withBusy(btn, async function () {
      try {
        var res = await fetchJSON('/api/v1/records/' + id + '/restore', {
          method: 'POST',
          headers: { 'X-CSRF-Token': csrf }
        }, 15000);
        if (res.status === 401) {
          goLogin();
          return;
        }
        if (res.data.ok) {
          toast('已恢复', 'success');
          setTimeout(reloadKeepingScroll, 600);
        } else {
          toast(res.data.error || '恢复失败', 'error');
        }
      } catch (err) {
        toast(err.message || '恢复失败', 'error');
      }
    });
  }

  window.RecordsDetail = {
    toggleDetail: toggleDetail,
    delRecord: delRecord,
    restoreRecord: restoreRecord,
    closeAllDetails: closeAllDetails
  };
})();
