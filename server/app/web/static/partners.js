var compareForm = document.getElementById('compare-form');
const menu = document.querySelector('.column-menu');
if (menu) {
  menu.querySelectorAll('[data-col]').forEach(box => {
    // 键取自勾选框自己的标签文本。列标题在下方排序增强里会被换成
    // <button>，若哪天菜单也复用标题节点，textContent 会带上 ↕ 之类的
    // 排序箭头，导致用户存下的显示偏好整批失效。这里只认标签本身。
    const label = box.closest('label');
    const name = (label.dataset.colLabel || label.textContent).trim();
    const key = 'partner-column-' + name;
    const cells = document.querySelectorAll('.directory-list tr > :nth-child(' + box.dataset.col + ')');
    const apply = () => {
      cells.forEach(cell => { cell.hidden = !box.checked; });
      window.scheduleTableFit?.();
    };
    try { box.checked = localStorage.getItem(key) !== 'hidden'; } catch (_) {}
    apply();
    box.onchange = () => {
      apply();
      try { localStorage.setItem(key, box.checked ? 'shown' : 'hidden'); } catch (_) {}
    };
  });
  document.addEventListener('click', e => { if (!menu.contains(e.target)) menu.open = false; });
  menu.onkeydown = e => {
    if (e.key === 'Escape' && menu.open) {
      menu.open = false;
      menu.querySelector('summary').focus();
    }
  };
}
if (compareForm) {
  function syncSelection() {
    var count = document.querySelectorAll('[name=compare]:checked').length;
    var btn = document.getElementById('compare-btn');
    btn.disabled = count < 2;
    btn.textContent = '对比代理 (' + count + '/4)';
    document.querySelectorAll('[name=compare]').forEach(function (box) {
      box.disabled = count >= 4 && !box.checked;
    });
  }
  document.addEventListener('change', syncSelection);
  window.addEventListener('pageshow', syncSelection);
  syncSelection();
}
document.querySelectorAll('.alias-panel form').forEach(function (form) {
  form.addEventListener('submit', async function (event) {
    event.preventDefault();
    var values = new FormData(form);
    var remove = values.get('action') === 'remove';
    if (values.get('alias') === values.get('canonical')) {
      toast('请选择两个不同的名称', 'error');
      return;
    }
    var ok = await confirmDialog({
      title: remove ? '解除合并统计？' : '合并代理统计？',
      message: values.get('alias') + ' → ' + values.get('canonical') +
        '。合并期间使用统一名称的档案，解除后恢复原档案。原始记录和已归档日报不变。',
      okText: remove ? '解除合并统计' : '确认合并统计',
      // 两者都可逆、都不动原始记录：焦点给「确认」，回车即可提交。
      // 统一按危险处理会让最常用的合并操作每次都要多按一次 Tab。
      danger: false
    });
    if (ok) form.submit();
  });
});

// 目录在服务器端已完整筛选，排序仅移动现有行，保留勾选的对比对象。
(() => {
  const table = document.querySelector('.directory-list table');
  if (!table) return;
  const keys = {'合作代理':'name','投稿总量':'calls','上期投稿':'prev','增减条数':'delta',
    '占比':'calls','期刊数量':'templates','有记录天数':'active','累计记录':'total','最近记录日期':'last'};
  const columns = [...table.tHead.rows[0].cells];
  const body = table.tBodies[0];
  const collator = new Intl.Collator('zh-CN',{numeric:true});
  // 标题文本先取一份：下面会把 th 内容换成按钮，卡片模式还要用原始标题
  const headings = columns.map(th => th.textContent.trim());
  columns.forEach(th => {
    const key = keys[th.textContent.trim()];
    if (!key) return;
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = th.textContent.trim();
    button.setAttribute('aria-label', '按' + th.textContent.trim() + '排序');
    th.replaceChildren(button);
    button.onclick = () => {
      const ascending = th.getAttribute('aria-sort') === 'descending';
      columns.forEach(c=>c.removeAttribute('aria-sort'));
      th.setAttribute('aria-sort', ascending ? 'ascending' : 'descending');
      const rows = [...body.rows].sort((a,b)=>{
        const x = a.dataset[key], y = b.dataset[key];
        // 缺失值一律沉底，且不随升降序翻转。原写法 `Number(!x)-Number(!y)`
        // 在只有一侧缺失时返回 ±1，与方向无关：降序时空值行会被排到
        // 最前面，升序时又混进有序行中间，两种读法都不对。
        if (!x || !y) {
          if (!x && !y) return 0;
          return x ? -1 : 1;
        }
        const diff = ['name','last'].includes(key) ? collator.compare(x,y) : Number(x)-Number(y);
        return ascending ? diff : -diff;
      });
      body.append(...rows);
    };
  });
  // 卡片模式按列序号取标题，这里把原始标题留在 th 上，避免它读到按钮文案
  columns.forEach((th, i) => { th.dataset.field = headings[i]; });
})();

// 手机卡片复用原表格的选择框、排序结果和链接。
(() => {
  const toggle = document.getElementById('directory-mode');
  const table = document.querySelector('.directory-list table');
  if (!toggle || !table) return;
  // 排序增强已把可排序列的标题换成按钮，textContent 会带 ↕/↑/↓。
  // 优先读它留在 th 上的原始标题，卡片里的字段名才是干净的列名。
  const labels = Array.from(table.tHead.rows[0].cells, cell =>
    cell.dataset.field || cell.textContent.trim());
  for (const row of table.tBodies[0].rows) {
    for (const cell of row.cells) cell.dataset.field = labels[cell.cellIndex];
  }
  const directory = table.closest('.directory');
  directory.classList.add('compact-directory');
  toggle.onclick = () => {
    const cards = directory.classList.toggle('compact-directory');
    toggle.textContent = cards ? '完整表格' : '精简卡片';
    toggle.setAttribute('aria-pressed', String(!cards));
    window.scheduleTableFit?.();
  };
})();
