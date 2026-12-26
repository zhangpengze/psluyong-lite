// 同一份日期序列供全站、代理、代理与期刊组合使用。所有名称都作为文本输出。
window.drawAcceptanceCharts = function (content) {
  const format = n => n.toLocaleString('zh-CN');
  const comparison = content.querySelector('[data-comparison]');
  if (comparison) draw(comparison, JSON.parse(comparison.dataset.comparison));
  const plot = content.querySelector('.ac-plot[data-series]');
  if (!plot) return;
  const points = JSON.parse(plot.dataset.series);
  function path(svg, d, color, fill = 'none') {
    const item = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    item.setAttribute('d', d);
    item.setAttribute('stroke', color);
    item.setAttribute('fill', fill);
    svg.append(item);
  }
  function trace(values, width, y) {
    return values.map((v,i) => (i ? 'L' : 'M') + (width*i/(values.length-1)).toFixed(2) + ' ' + y(v).toFixed(2)).join('');
  }
  function spark(svg, values) {
    const min = Math.min(...values), spread = Math.max(...values) - min;
    const d = trace(values, 110, v => spread ? 32 - 28*(v-min)/spread : 20);
    path(svg, d, 'currentColor');
    path(svg, d + 'L110 36H0Z', 'none', 'currentColor');
  }
  for (const svg of content.querySelectorAll('.ac-spark')) {
    spark(svg, points.map(p => p[svg.dataset.metric]));
  }
  draw(plot, points);

  // 组合只显示本期投稿，整行趋势还包含其他组合的历史次数。
  function series(groups) {
    const result = points.map(({day,prior_day}) => ({day, prior_day, success:0, prior:0}));
    for (const group of groups) {
      for (const [i, n] of group) {
        if (i < 0) result[result.length + i].prior += n;
        else result[i].success += n;
      }
    }
    return result;
  }
  const dialog = content.querySelector('.ac-trend-dialog');
  if (!dialog) return;
  dialog.onclick = event => { if (event.target === dialog) dialog.close(); };
  const meta = content.querySelector('.ac-meta').dataset;
  for (const row of content.querySelectorAll('tr[data-history]')) {
    const history = JSON.parse(row.dataset.history);
    const all = series([...Object.values(history), JSON.parse(row.dataset.other)]);
    spark(row.querySelector('.ac-row-trend svg'), all.map(p => p.success));
    row.onclick = event => {
      const button = event.target.closest('.ac-trend-button,.ac-row-trend');
      if (!button) return;
      const item = button.dataset.item;
      const data = item === undefined ? all : series([history[item]]);
      const single = meta.start === meta.end;
      const current = single ? data.at(-1).success : data.reduce((sum,p) => sum+p.success,0);
      const previous = single ? data.at(-2).success : data.reduce((sum,p) => sum+p.prior,0);
      const diff = current - previous;
      dialog.querySelector('h2').textContent = button.title;
      const totals = dialog.querySelectorAll('.ac-trend-totals b');
      totals[0].textContent = format(current) + ' 个';
      totals[1].textContent = format(previous) + ' 个';
      const ongoing = meta.end === meta.today;
      totals[2].textContent = ongoing ? '进行中' : diff ? (diff > 0 ? '+' : '') + format(diff) + ' 个' : '持平';
      totals[2].className = ongoing ? '' : diff > 0 ? 'ac-rise' : diff < 0 ? 'ac-fall' : '';
      const link = dialog.querySelector('.ac-trend-foot a');
      const record = button.parentElement.querySelector('.ac-count,.ac-sum a');
      link.hidden = !record;
      if (record) link.href = record.href;
      const best = data.reduce((a,b) => b.success > a.success ? b : a);
      dialog.querySelector('.ac-trend-foot span').textContent = best.success ?
        '单日最高 ' + best.day + ' · ' + format(best.success) + ' 个' : '本段趋势暂无投稿';
      draw(dialog.querySelector('.ac-plot'), data);
      dialog.showModal();
    };
  }

  function draw(plot, points) {
    const last = points.length - 1;
    const lines = plot.querySelector('.ac-lines');
    const x = i => i / last;
    const peak = Math.max(1, ...points.map(p => Math.max(p.success, p.prior)));
    const magnitude = 10 ** Math.floor(Math.log10(peak / 4));
    const step = Math.max(1, Math.ceil(peak / 4 / magnitude) * magnitude);
    const max = step * 4;
    const y = v => 180 * (1 - v / max);
    function tick(parent, text, left) {
      const label = document.createElement('span');
      label.textContent = text;
      if (left != null) label.style.left = left + '%';
      parent.append(label);
    }
    const axis = plot.querySelector('.ac-axis');
    axis.replaceChildren();
    for (let i = 4; i >= 0; i--) tick(axis, format(i * step));
    const ticks = plot.querySelector('.ac-ticks');
    ticks.replaceChildren();
    const divisions = Math.min(last, 6);
    for (let i = 0; i <= divisions; i++) {
      const idx = Math.round(i * last / divisions);
      const day = points[idx].day;
      tick(ticks, day.includes(' ') ? day.slice(11) : day.slice(5).replace('-', '/'), x(idx) * 100);
    }
    const svg = lines.querySelector('svg');
    svg.replaceChildren();
    const current = trace(points.map(p => p.success), 600, y);
    path(svg, current + 'L600 180H0Z', 'none', 'var(--primary)');
    path(svg, trace(points.map(p => p.prior), 600, y), 'var(--ac-teal)');
    path(svg, current, 'var(--primary)');

    let index = last;
    const cursor = lines.querySelector('.ac-cursor');
    function read(i, visible = true) {
      index = Math.min(last, Math.max(0, i));
      const p = points[index];
      const text = p.day + '　' + format(p.success) + ' 个\n' + p.prior_day + '　' + format(p.prior) + ' 个';
      cursor.hidden = !visible;
      cursor.style.left = x(index)*100 + '%';
      cursor.classList.toggle('ac-flip', x(index) > 0.5);
      cursor.children[0].style.top = y(p.success)/1.8 + '%';
      cursor.children[1].style.top = y(p.prior)/1.8 + '%';
      cursor.querySelector('output').textContent = text;
      lines.setAttribute('aria-valuenow', index + 1);
      lines.setAttribute('aria-valuetext', text);
    }
    read(last, false);
    function inspect(event) {
      const rect = lines.getBoundingClientRect();
      read(Math.round((event.clientX - rect.left) / rect.width * last));
    }
    lines.onpointermove = lines.onpointerdown = inspect;
    lines.onpointerleave = e => { if (e.pointerType !== 'touch') cursor.hidden = true; };
    lines.onfocus = () => read(index);
    lines.onblur = () => { cursor.hidden = true; };
    lines.onkeydown = event => {
      const keys = {ArrowLeft:index-1, ArrowRight:index+1, ArrowDown:index-1, ArrowUp:index+1, Home:0, End:last};
      if (event.key === 'Escape') cursor.hidden = true;
      if (Object.hasOwn(keys, event.key)) {
        event.preventDefault();
        read(keys[event.key]);
      }
    };
  }
};
