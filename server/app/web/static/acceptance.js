(() => {
  const root = document.getElementById('dashboard-root');
  const get = selector => root.querySelector(selector);
  const content = get('#ac-content');
  const status = get('#ac-message');
  const refreshButton = get('#refresh-btn');
  const refreshLabel = refreshButton.querySelector('span');
  const form = get('.ac-search');
  const dates = get('#ac-dates');
  const period = get('#ac-period');
  const poll = get('#poll');
  const menu = get('.ac-menu');
  const stored = 'acceptance-view-v2-' + root.dataset.account;
  const url = new URL(location.href);
  let last = content.innerHTML.trim(), busy = false, etag = '', timer;
  let flight, outcome = 'ok';
  const tools = window.installAcceptanceTools(root, async ()=>{
    if (flight) await flight;
    return refresh(true,true);
  });
  url.searchParams.set('range', root.dataset.range);
  url.searchParams.set('partial', '1');

  // 入口使用服务端的今天，只恢复布局和排序，忽略旧版本保存的日期。
  function remember() {
    const meta = get('.ac-meta').dataset;
    const prefs = new URLSearchParams();
    if (root.dataset.layout !== 'journal') prefs.set('layout', root.dataset.layout);
    if (meta.template === '1') prefs.set('by', meta.by);
    if (meta.dir === 'asc') prefs.set('dir', 'asc');
    try {
      if (!location.search) {
        const saved = new URLSearchParams(localStorage.getItem(stored) || '');
        const view = new URLSearchParams();
        for (const key of ['layout','by','dir']) {
          if (saved.has(key)) view.set(key, saved.get(key));
        }
        if (String(view) !== String(prefs)) {
          const to = new URL(location.href);
          to.search = view;
          location.replace(to);
          return;
        }
      }
      if (!url.searchParams.get('q')) localStorage.setItem(stored, String(prefs));
    } catch (_) {}
  }
  remember();
  get('#ac-reset').onclick = () => {
    try { localStorage.removeItem(stored); localStorage.removeItem('dashboard-poll'); } catch (_) {}
    location.assign(location.pathname);
  };
  const present = get('#present');
  present.hidden = !document.fullscreenEnabled;
  present.onclick = async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else await root.requestFullscreen();
    } catch {
      window.toast?.('浏览器未允许切换大屏模式', 'error');
    }
  };
  document.addEventListener('fullscreenchange', () => {
    present.title = document.fullscreenElement === root ? '退出大屏模式' : '大屏模式';
    present.setAttribute('aria-label', present.title);
  });
  document.addEventListener('click', event => {
    if (!menu.contains(event.target) || event.target.closest('a')) menu.open = false;
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && menu.open) {
      menu.open = false;
      menu.querySelector('summary').focus();
    }
  });

  const custom = get('#ac-custom');
  const mobileTools = get('.ac-mobile-tools');
  if (mobileTools) mobileTools.onclick = () => {
    const open = mobileTools.getAttribute('aria-expanded') !== 'true';
    mobileTools.setAttribute('aria-expanded', String(open));
    if (!open && !dates.hidden) {
      cancelDates();
      mobileTools.focus();
    }
  };
  const start = form.elements.start, end = form.elements.end;
  const dateError = get('#ac-date-error');
  const single = get('#ac-single'), interval = get('#ac-interval');
  function setMode(oneDay) {
    single.setAttribute('aria-pressed', String(oneDay));
    interval.setAttribute('aria-pressed', String(!oneDay));
    get('#ac-start-label').textContent = oneDay ? '选择日期' : '开始日期';
    get('#ac-end-label').hidden = oneDay;
    if (oneDay) end.value = start.value;
    dateError.hidden = true;
  }
  function showDates(open, oneDay = false) {
    dates.hidden = !open;
    custom.setAttribute('aria-expanded', String(open));
    start.disabled = end.disabled = period.value !== 'custom';
    setMode(oneDay);
    if (open) start.focus();
  }
  function openDates() {
    period.value = 'custom';
    showDates(true, root.dataset.range === 'custom' && start.value === end.value);
  }
  function cancelDates() {
    period.value = root.dataset.range;
    start.value = root.dataset.start;
    end.value = root.dataset.end;
    showDates(false);
    custom.focus();
  }
  showDates(false);
  custom.onclick = () => dates.hidden ? openDates() : cancelDates();
  single.onclick = () => setMode(true);
  interval.onclick = () => setMode(false);
  get('#ac-cancel').onclick = cancelDates;
  dates.oninput = () => {
    if (get('#ac-end-label').hidden) end.value = start.value;
    dateError.hidden = true;
  };
  dates.onkeydown = event => {
    if (event.key === 'Escape') cancelDates();
  };
  period.onchange = () => {
    if (period.value === 'custom') openDates();
    else {
      showDates(false);
      if (form.requestSubmit) form.requestSubmit();
      else form.submit();
    }
  };
  form.onsubmit = event => {
    if (period.value !== 'custom') return;
    const days = (end.valueAsNumber - start.valueAsNumber) / 86400000;
    if (days >= 0 && days < 366) return;
    event.preventDefault();
    dateError.textContent = days < 0 ? '开始日期不能晚于结束日期' : '自定义区间最长 366 天';
    dateError.hidden = false;
  };

  function fit() {
    const scroll = get('.ac-scroll');
    if (!scroll) {
      content.classList.remove('ac-compact');
      return;
    }
    const width = scroll.clientWidth;
    const minimum = (width > 870 ? 318 : 245) + Number(scroll.dataset.columns)*114;
    const compact = content.clientWidth <= 640;
    content.classList.toggle('ac-compact', compact);
    const matrix = get('.ac-matrix');
    if (matrix) {
      matrix.style.minWidth = compact ? '' : minimum + 'px';
      const headers = [...matrix.tHead.rows[0].cells];
      matrix.querySelectorAll('.ac-fixed').forEach(cell=>cell.classList.remove('ac-fixed'));
      if (compact || !Number(scroll.dataset.fixed) || scroll.scrollWidth<=width) return;
      let left = headers[0].offsetWidth;
      for (let i=2;i<2+Number(scroll.dataset.fixed);i++) {
        if (left+headers[i].offsetWidth>width*.58) break;
        for (const row of matrix.rows) {
          row.cells[i].style.setProperty('--ac-left',left+'px');
          row.cells[i].classList.add('ac-fixed');
        }
        left += headers[i].offsetWidth;
      }
    }
  }
  new ResizeObserver(fit).observe(root);
  content.classList.add('ac-first');
  setTimeout(()=>content.classList.remove('ac-first'),600);
  window.drawAcceptanceCharts(content);
  fit();
  const openAnalysis = () => {
    const box = get('#ac-analysis');
    if (!box) return;
    box.open = true;
    box.querySelector('summary')?.focus({preventScroll:true});
    box.scrollIntoView({block:'start'});
  };
  if (root.dataset.analysis === '1') openAnalysis();
  function expand(button, on) {
    button.closest('tr').classList.toggle('ac-expanded', on);
    button.setAttribute('aria-expanded', String(on));
    button.textContent = on ? '收起 ∧' : button.dataset.label;
  }
  content.addEventListener('click', event => {
    if (event.target.closest('.ac-spark-link') && !event.defaultPrevented && event.button === 0 &&
        !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey) {
      event.preventDefault();
      openAnalysis();
    }
    const more = event.target.closest('.ac-more');
    if (more) expand(more, more.getAttribute('aria-expanded') !== 'true');
  });
  let highlighted = [];
  function highlight(event) {
    highlighted.forEach(el=>el.classList.remove('ac-highlight'));
    highlighted = [];
    const cell = event.target.closest('td');
    if (!cell || ['pointerleave','focusout'].includes(event.type)) return;
    const table = cell.closest('table');
    if (!table || content.classList.contains('ac-compact')) return;
    highlighted = [...table.rows].map(r=>r.cells[cell.cellIndex]).filter(Boolean);
    highlighted.forEach(el=>el.classList.add('ac-highlight'));
  }
  for (const type of ['pointerover','pointerleave','focusin','focusout']) content.addEventListener(type,highlight);

  function update(html, manual) {
    // 对比服务器原文，忽略展开状态、悬停样式等本地交互。
    const fragment = document.createElement('template');
    fragment.innerHTML = html;
    const meta = fragment.content.querySelector('.ac-meta')?.dataset;
    if (!meta?.export) throw new Error('invalid overview');
    if (root.dataset.account !== meta.account) { location.reload(); return false; }
    const markup = fragment.innerHTML.trim();
    if (markup === last) return true;
    const scroll = get('.ac-scroll');
    const old = [...content.querySelectorAll('tr[data-history]')];
    const expanded = new Set(old.filter(r=>r.classList.contains('ac-expanded')).map(tools.rowKey));
    if (get('dialog[open]') || (!manual && (tools.isSaving() || scroll?.scrollTop || scroll?.scrollLeft || expanded.size || window.scrollY > 20 ||
        content.contains(document.activeElement) || get('details[open]') || !dates.hidden ||
        (matchMedia('(hover:hover)').matches && get('tbody:hover, .ac-lines:hover, .ac-rank-link:hover'))))) {
      status.textContent = '有新数据，点击刷新更新当前视图';
      status.hidden = false;
      refreshLabel.textContent = '有更新';
      refreshButton.setAttribute('aria-label','有更新，点击刷新');
      return false;
    }
    if (root.dataset.end !== meta.end || root.dataset.start !== meta.start || root.dataset.today !== meta.today) {
      location.reload();
      return false;
    }
    const top = scroll?.scrollTop || 0, left = scroll?.scrollLeft || 0;
    const edge = get('thead')?.getBoundingClientRect().bottom || 0;
    const anchor = old.find(r=>r.getBoundingClientRect().bottom > Math.max(0,edge));
    const y = anchor?.getBoundingClientRect().top;
    const analysisOpen = get('#ac-analysis')?.open;
    const opened = ['.ac-columns','#ac-watch','#ac-brief','#oi-changes'].filter(s=>get(s)?.open);
    const allRows = get('.ac-meta').dataset.pages === '1';
    content.classList.remove('ac-first');
    content.replaceChildren(fragment.content);
    window.drawAcceptanceCharts(content);
    tools.refreshState();
    get('#export-overview').href = meta.export;
    for (const s of opened) if (get(s)) get(s).open = true;
    if (analysisOpen) get('#ac-analysis').open = true;
    fit();
    let same;
    for (const row of content.querySelectorAll('tr[data-history]')) {
      const more = row.querySelector('.ac-more');
      if (more && expanded.has(tools.rowKey(row))) expand(more,true);
      if (anchor && tools.rowKey(row) === tools.rowKey(anchor)) same = row;
    }
    const next = get('.ac-scroll');
    next?.scrollTo(left,top);
    if (same && (top || window.scrollY > 20)) {
      const delta = same.getBoundingClientRect().top-y;
      if (top) next.scrollTop += delta;
      else window.scrollBy(0,delta);
    }
    tools.highlightChanges(old,allRows);
    last = markup;
    return true;
  }
  function setStatus(state,checked) {
    const stamp = get('#ac-checked');
    if (checked) stamp.dataset.checked = checked;
    outcome = state;
    const paused = poll.value === '0';
    stamp.dataset.state = state==='ok' && paused ? 'paused' : state;
    const prefix = state==='failed' ? '刷新失败 · 上次成功 ' :
      state==='waiting' ? '有更新 · 当前视图检查于 ' : '已检查 ';
    stamp.textContent = (paused?'自动刷新已暂停 · ':'') + prefix + stamp.dataset.checked;
  }
  function refresh(manual = false,pin = false) {
    if (busy || (tools.isSaving() && !pin)) return flight;
    flight = load(manual,pin);
    return flight;
  }
  async function load(manual,pin) {
    busy = true;
    refreshButton.disabled = true;
    const controller = new AbortController();
    const timeout = setTimeout(()=>controller.abort(),15000);
    try {
      const res = await fetch(url, {
        signal:controller.signal, cache:'no-store',
        headers:etag ? {'If-None-Match':etag} : {}
      });
      if (res.redirected || res.status===401) { location.reload(); return; }
      if (res.status!==304) {
        if (!res.ok) throw new Error();
        if (!update(await res.text(), manual)) { setStatus('waiting'); return false; }
        etag = res.headers.get('ETag') || '';
      }
      status.hidden = true;
      refreshLabel.textContent = '刷新';
      refreshButton.setAttribute('aria-label','刷新');
      if (manual && !pin) window.toast?.('投稿数据已刷新', 'success');
      setStatus('ok',res.headers.get('X-Overview-Checked'));
      return true;
    } catch (_) {
      setStatus('failed');
      status.textContent = '未能刷新，仍显示上次数据，请稍后重试';
      status.hidden = false;
      return false;
    } finally {
      clearTimeout(timeout);
      refreshButton.disabled = false;
      busy = false;
    }
  }
  function schedule() {
    setStatus(outcome);
    clearInterval(timer);
    if (poll.value !== '0') timer = setInterval(()=>{ if (!document.hidden) refresh(); }, Number(poll.value)*1000);
  }
  try {
    const mode = localStorage.getItem('dashboard-poll');
    if (['0','30','60'].includes(mode)) poll.value = mode;
  } catch (_) {}
  poll.onchange = () => {
    try { localStorage.setItem('dashboard-poll',poll.value); } catch (_) {}
    schedule();
  };
  document.addEventListener('visibilitychange',()=>{ if (!document.hidden && poll.value !== '0') refresh(); });
  refreshButton.onclick = () => refresh(true);
  schedule();
})();
