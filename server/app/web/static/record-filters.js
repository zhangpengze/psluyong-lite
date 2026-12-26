// 只在本标签页内保存已执行的查询，快捷日期按再次打开时的业务日计算。
(() => {
  const key = 'records-filter-' + document.getElementById('records-root').dataset.account;
  const save = document.getElementById('save-filter');
  const open = document.getElementById('saved-filter');
  const clear = document.getElementById('clear-filter');
  function render() {
    const saved = sessionStorage.getItem(key);
    clear.hidden = open.hidden = saved === null;
    if (saved === null) return;
    const params = new URLSearchParams(saved);
    // 快捷区间存的是相对档位（近 7 天），打开时要按当天的业务日重算。
    // 原实现只在 chip 的 period 与保存值相等时才刷新日期，而"全部"档
    // 以及员工从别的入口进来的链接都可能不带 period —— 那时 saved 里
    // 的旧日期会被原样沿用，标签写着"近 7 天"、查的却是上周那七天。
    const wanted = params.get('period');
    if (wanted) {
      for (const chip of document.querySelectorAll('#filter-form .quick-ranges a.chip')) {
        const dates = new URL(chip.href).searchParams;
        if (dates.get('period') !== wanted) continue;
        for (const k of ['start','end']) {
          if (dates.has(k)) params.set(k, dates.get(k));
        }
        break;
      }
    }
    open.href = '/records?' + params;
    open.title = '仅在此标签页保存一组查询';
  }
  try {
    render();
    save.hidden = false;
    save.title = '在此标签页保存已应用的条件，替换上次保存的查询';
    save.onclick = () => {
      const exportLink = document.querySelector('#records-root .page-head a[rel="nofollow"]');
      const params = new URL(exportLink.href).searchParams;
      // 服务端会把日期反推成匹配的快捷档位并标 aria-current，URL 里
      // 却不一定带 period（从侧栏、总览明细进来时就没有）。原来要求
      // URL 已有 period 才记录，于是"进来就是近 7 天 → 直接保存"存下的
      // 是一组死日期，明天打开还查今天这七天。以高亮档位为准即可。
      const active = document.querySelector('#filter-form .quick-ranges a[aria-current]');
      const period = active && new URL(active.href).searchParams.get('period');
      if (period) params.set('period', period);
      try {
        sessionStorage.setItem(key,params.toString());
        render();
        toast('已保存到当前标签页', 'success');
      } catch (_) { toast('无法保存查询', 'error'); }
    };
    clear.onclick = () => { sessionStorage.removeItem(key); render(); };
  } catch (_) { /* 浏览器禁用存储时仍可使用普通筛选 */ }
})();
