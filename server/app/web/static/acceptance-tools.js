/* 仅增强已有的明细链接。新窗口、键盘修饰键与无脚本访问继续使用完整记录页。 */
window.installAcceptanceTools = function(root, reloadPins) {
  const find = selector => root.querySelector(selector);
  const content = find('#ac-content');
  const drawer = find('#ac-drawer');
  const panel = find('#ac-drawer-content');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let active, saving = false;

  async function preview(link) {
    active?.abort();
    const request = active = new AbortController();
    const url = new URL(link.href);
    find('#ac-all').href = url.href;
    url.searchParams.set('preview','1');
    panel.textContent = '正在查询录用记录…';
    drawer.showModal();
    panel.scrollTop = 0;
    const timeout = setTimeout(()=>request.abort(),15000);
    try {
      const res = await fetch(url,{cache:'no-store',signal:request.signal});
      if (active !== request) return;
      if (res.redirected || res.status === 401) { location.reload(); return; }
      if (!res.ok) throw Error();
      const t = document.createElement('template');
      t.innerHTML = await res.text();
      if (!t.content.querySelector('.ac-preview')) throw Error();
      if (active === request) panel.replaceChildren(t.content);
    } catch {
      if (active === request) panel.textContent = '暂时无法读取明细，请重试或查看全部记录。';
    } finally {
      clearTimeout(timeout);
    }
  }
  drawer.addEventListener('close',()=>{
    if (drawer.open) return;
    active?.abort();
    active = null;
    panel.replaceChildren();
  });
  drawer.addEventListener('click',e=>{
    if (e.target===drawer && e.clientX<drawer.getBoundingClientRect().left) drawer.close();
  });
  panel.addEventListener('error',e=>{
    if (e.target.matches('img')) e.target.alt='图像不可用';
  },true);

  async function pin(btn) {
    if (saving) return;
    const on = btn.getAttribute('aria-pressed') !== 'true';
    const {kind,name} = btn.dataset;
    const controller = new AbortController();
    const timer = setTimeout(()=>controller.abort(),15000);
    saving = true;
    btn.setAttribute('aria-busy','true');
    try {
      const res = await fetch(root.dataset.pinUrl,{
        method:'POST', signal:controller.signal,
        body:new URLSearchParams({kind,name,on:on?'1':'0'}),
        headers:{'X-CSRF-Token':document.querySelector('meta[name="csrf-token"]').content}
      });
      if (res.redirected || res.status===401) { location.reload(); return; }
      if (!res.ok || !(await res.json()).ok) throw Error();
      const ok = await reloadPins();
      if (!ok) { window.toast('偏好已保存，请刷新后查看','info'); return; }
      const target = [...content.querySelectorAll('.ac-star')].find(el=>
        el.dataset.kind===kind && el.dataset.name===name && el.getClientRects().length);
      (target || find('#ac-watch summary'))?.focus({preventScroll:true});
      window.toast(kind==='journal' ? (on?'已固定到前列':'已取消固定') :
        (on?'已关注并置顶，可在「我的关注」查看':'已取消关注'),'success');
    } catch {
      window.toast('未能确认保存结果，请刷新后核对','error');
    } finally {
      clearTimeout(timer);
      saving = false;
      btn.removeAttribute('aria-busy');
    }
  }

  async function copy() {
    const text = find('#ac-brief-text');
    const range = window.getSelection();
    try {
      await navigator.clipboard.writeText(text.textContent);
    } catch {
      range.selectAllChildren(text);
      try {
        if (!document.execCommand('copy')) throw Error();
        range.removeAllRanges();
      } catch {
        window.toast('摘要已选中，请手动复制','info');
        return;
      }
    }
    window.toast('已复制投稿摘要','success');
  }

  content.addEventListener('click',e=>{
    const link = e.target.closest('.ac-count,.ac-sum a,.ac-rank-link');
    if (link && !e.defaultPrevented && e.button===0 && !e.ctrlKey && !e.metaKey &&
        !e.altKey && !e.shiftKey && drawer.showModal) {
      e.preventDefault();
      preview(link);
    }
    const star = e.target.closest('.ac-star');
    if (star) pin(star);
    if (e.target.closest('#ac-copy')) copy();
  });
  content.addEventListener('click',e=>{
    const link=e.target.closest('a[data-analysis]');
    if (!link) return;
    e.preventDefault();
    const target=link.hash ? document.querySelector(link.hash) : null;
    if (!target) return;
    target.scrollIntoView({block:'start'});
  });

  function refreshState() {
    const meta = find('.ac-meta').dataset;
    find('#ac-received').textContent = meta.received ? '筛选内最近入库 ' + meta.received : '筛选内暂无成功投稿';
    const sync = find('#ac-sync');
    if (sync) {
      sync.hidden = !meta.notice;
      sync.textContent = meta.notice + ' ›';
      document.getElementById('nav-health')?.dispatchEvent(new CustomEvent('sync-count',{detail:Number(meta.attention)}));
    }
  }
  refreshState();

  const rowKey = row => row.dataset.journal ?? row.dataset.partner;
  function highlightChanges(oldRows,allRows) {
    if (reduced.matches) return;
    const byName = new Map(oldRows.map(row=>[rowKey(row),row]));
    for (const row of content.querySelectorAll('tr[data-history]')) {
      const old = byName.get(rowKey(row));
      // 新进入分页的行没有可比基数，不能把其全部投稿误报为新增。
      if (!old && !allRows) continue;
      const delta = Number(row.dataset.count)-Number(old?.dataset.count || 0);
      if (delta) {
        const badge = document.createElement('output');
        badge.className = 'ac-increment';
        badge.textContent = (delta>0?'+':'')+delta+' 个';
        badge.title = '与刷新前相比';
        row.querySelector('.ac-sum>div').append(badge);
        setTimeout(()=>badge.remove(),3200);
      }
      const values = new Map();
      old?.querySelectorAll('.ac-cell').forEach(cell=>{
        values.set(cell.querySelector('[data-item]').dataset.item,cell.dataset.count);
      });
      row.querySelectorAll('.ac-cell').forEach(cell=>{
        const before = values.get(cell.querySelector('[data-item]').dataset.item) || '0';
        if (cell.dataset.count!==before) {
          cell.classList.add('ac-changed');
          cell.addEventListener('animationend',()=>cell.classList.remove('ac-changed'),{once:true});
        }
      });
    }
  }
  return {refreshState,highlightChanges,rowKey,isSaving:()=>saving};
};
