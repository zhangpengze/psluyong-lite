(() => {
  const root = document.documentElement;
  const rail = document.querySelector('#rail');

  /* ---------- 站内定位参数 _anchor ----------
     模板里十几处链接写的是 ?_anchor=recycle / ac-details / system-status，
     用查询参数而不是 #fragment，是因为这些 URL 还要带筛选条件、
     并且由 url_for 统一生成。但这个参数一直没有任何消费方：点回收站
     「下一页」、切换核对区间、从总览点「系统状态 N 项需关注」，页面都
     停在最顶上，用户得自己往下找刚点的那一块。
     这里统一落地：展开折叠祖先、滚到目标、把焦点交给它，
     键盘与读屏用户也真的落在目标上。 */
  function revealAnchor() {
    let id = '';
    try {
      id = new URLSearchParams(location.search).get('_anchor') || '';
    } catch (_) { return; }
    if (!id || !/^[A-Za-z][\w-]*$/.test(id)) return;
    const target = document.getElementById(id);
    if (!target) return;
    // 目标本身或祖先可能是折叠的 <details>（回收站、趋势分析）
    for (let el = target; el; el = el.parentElement) {
      if (el.tagName === 'DETAILS') el.open = true;
    }
    target.scrollIntoView({ block: 'start' });
    if (!target.hasAttribute('tabindex')) target.setAttribute('tabindex', '-1');
    target.focus({ preventScroll: true });
  }
  // 表格限高会改变文档高度，等它算完再定位，否则滚动位置会被随后的重排带偏
  requestAnimationFrame(() => requestAnimationFrame(revealAnchor));

  const about = document.querySelector('#about-system');
  const accountMenu = document.querySelector('.account-menu');
  const runtime = {
    fingerprint: document.querySelector('meta[name="runtime-fingerprint"]')?.content || '',
    started: document.querySelector('meta[name="runtime-started"]')?.content || '',
    mode: document.querySelector('meta[name="runtime-mode"]')?.content || '',
  };
  document.querySelector('.brand').onclick = () => {
    about.querySelector('[data-runtime-version]').textContent =
      `${runtime.fingerprint.slice(0, 12) || '未知'} · ${runtime.mode === 'development' ? '开发' : runtime.mode}`;
    about.querySelector('[data-runtime-started]').textContent = runtime.started || '未知';
    about.showModal();
  };
  about.onclick = event => { if (event.target === about) about.close(); };
  document.addEventListener('click', event => {
    if (accountMenu && accountMenu.open && !accountMenu.contains(event.target)) accountMenu.open = false;
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && accountMenu?.open) {
      accountMenu.open = false;
      accountMenu.querySelector('summary')?.focus();
    }
  });
  const label = (btn, text) => {
    btn.title = text;
    btn.setAttribute('aria-label', text);
  };
  function navLabel(link) {
    if (!link) return;
    const badge = link.querySelector('.nav-issues');
    const alert = link.querySelector('.nav-alert');
    const name = [...link.childNodes].filter(node => node.nodeType === Node.TEXT_NODE)
      .map(node => node.textContent.trim()).join('');
    label(link, name
      + (badge ? '，' + badge.textContent + ' 组待核查' : '')
      + (alert ? '，系统状态有异常' : ''));
  }
  document.querySelectorAll('.sidebar nav a').forEach(navLabel);
  function setSyncBadge(link, count) {
    let markers = link.querySelector('.nav-markers');
    if (!markers && count > 0) {
      markers = document.createElement('span');
      markers.className = 'nav-markers';
      link.append(markers);
    }
    markers?.querySelector('.nav-issues')?.remove();
    if (markers && count > 0) {
      const badge = document.createElement('span');
      badge.className = 'nav-issues';
      badge.textContent = count;
      badge.title = count + ' 组员工与设备待核查';
      markers.append(badge);
    }
    if (markers && !markers.children.length) markers.remove();
  }
  ['#nav-health', '#nav-health-more'].forEach(selector => document.querySelector(selector)?.addEventListener('sync-count', event => {
    const link = event.currentTarget;
    setSyncBadge(link, event.detail);
    navLabel(link);
  }));
  function revealActiveNav() {
    const nav = document.querySelector('.sidebar nav');
    const active = nav && nav.querySelector('a.active');
    if (!nav || !active || nav.scrollWidth <= nav.clientWidth + 1) return;
    const navRect = nav.getBoundingClientRect();
    const activeRect = active.getBoundingClientRect();
    if (activeRect.left < navRect.left || activeRect.right > navRect.right) {
      nav.scrollLeft += activeRect.left - navRect.left - (navRect.width - activeRect.width) / 2;
    }
  }
  requestAnimationFrame(revealActiveNav);
  window.addEventListener('resize', revealActiveNav);
  const nav = document.querySelector('.sidebar nav');
  function navHints() {
    if (!nav) return;
    nav.classList.toggle('nav-left',nav.scrollLeft > 2);
    nav.classList.toggle('nav-right',nav.scrollWidth-nav.clientWidth-nav.scrollLeft > 2);
  }
  nav?.addEventListener('scroll',navHints,{passive:true});
  if (nav) new ResizeObserver(navHints).observe(nav);
  navHints();
  function syncRail() {
    label(rail, root.classList.contains('compact-nav') ? '展开导航' : '折叠导航');
  }
  syncRail();
  rail.onclick = () => {
    const compact = root.classList.toggle('compact-nav');
    try { localStorage.setItem('manager-rail', compact ? '1' : '0'); } catch (_) {}
    syncRail();
    window.scheduleTableFit?.();
  };
  const panel = document.querySelector('#health-panel');
  if (panel) {
    function filterRows() {
      const only = panel.querySelector('#issues-only')?.checked;
      panel.querySelectorAll('[data-issue="0"],.quiet-group').forEach(el => { el.hidden = !!only; });
    }
    panel.addEventListener('change', filterRows);
    window.addEventListener('pageshow', filterRows);
    let loading = false;
    let updated = Date.now();
    async function refresh(manual = false) {
      if (document.hidden || loading || (!manual && Date.now() - updated < 55000)) return;
      loading = true;
      const button = panel.querySelector('#health-refresh');
      button.textContent = '检查中…';
      button.setAttribute('aria-busy', 'true');
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 15000);
      try {
        const response = await fetch(location.href, {cache:'no-store', signal:controller.signal});
        if (response.redirected || response.status === 403) { location.reload(); return; }
        if (!response.ok) throw new Error();
        const doc = new DOMParser().parseFromString(await response.text(), 'text/html');
        const next = doc.querySelector('#health-panel');
        if (!next) throw new Error();
        const filter = next.querySelector('#issues-only');
        if (filter && !filter.disabled) filter.checked = !!panel.querySelector('#issues-only')?.checked;
        panel.querySelectorAll('details[open]').forEach(el => {
          const group = doc.getElementById(el.id);
          if (group) group.open = true;
        });
        const focused = document.activeElement;
        const anchor = [...panel.querySelectorAll('section,details, .page-head')].find(el =>
          el.getBoundingClientRect().top >= 0 && el.getBoundingClientRect().height > 0);
        const anchorId = anchor?.id;
        const anchorTop = anchor?.getBoundingClientRect().top;
        const selector = ['issues-only', 'health-refresh'].includes(focused.id) ? '#' + focused.id :
          focused.matches('#health-panel details > summary') ? '#' + focused.parentElement.id + ' summary' : null;
        panel.replaceChildren(...next.childNodes);
        filterRows();
        const restored = anchorId && document.getElementById(anchorId);
        if (restored && window.scrollY > 0) window.scrollBy(0, restored.getBoundingClientRect().top - anchorTop);
        if (selector) panel.querySelector(selector)?.focus({preventScroll:true});
        const link = document.querySelector('.sidebar a.active');
        link?.querySelector('.nav-markers')?.remove();
        const markers = doc.querySelector('.sidebar a.active .nav-markers');
        if (markers && link) link.append(markers);
        navLabel(link);
        if (manual) toast('核对结果已更新', 'success');
        updated = Date.now();
      } catch (_) {
        panel.querySelector('#stale-check').hidden = false;
        if (manual) toast('检查失败，仍显示上次结果', 'error');
      } finally {
        clearTimeout(timer);
        button.textContent = '重新检查';
        button.removeAttribute('aria-busy');
        loading = false;
      }
    }
    panel.addEventListener('click', event => {
      if (!event.target.closest('#health-refresh') || event.ctrlKey || event.metaKey || event.shiftKey) return;
      event.preventDefault();
      refresh(true);
    });
    setInterval(refresh, 60000);
    document.addEventListener('visibilitychange', () => refresh());
  }

})();
