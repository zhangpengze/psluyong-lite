/* 版本选择、明细导航和日报操作。打印保留全部明细。 */
(function () {
  'use strict';
  const root = document.getElementById('reports-root');
  if (!root) return;
  const downloads = root.querySelector('.report-download');
  if (downloads) {
    document.addEventListener('click', event => {
      if (!downloads.contains(event.target) || event.target.closest('button,a')) downloads.open = false;
    });
    document.addEventListener('keydown', event => {
      if (event.key === 'Escape' && downloads.open) {
        downloads.open = false;
        downloads.querySelector('summary').focus();
      }
    });
  }
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const version = document.getElementById('rp-version');
  if (version) version.addEventListener('change', () => {
    if (version.value) location.assign(version.value);
  });

  const rangeNote = document.getElementById('rp-range-note');
  if (rangeNote) {
    const start = document.getElementById('rp-date');
    const end = root.querySelector('input[name=end]');
    const checkRange = () => {
      const days = (end.valueAsNumber - start.valueAsNumber) / 86400000 + 1;
      const message = days < 1 ? '结束日期不能早于开始日期' : days > 366 ? '最多选择 366 天，请缩短区间' : '';
      end.setCustomValidity(message);
      rangeNote.classList.toggle('invalid', !!message);
      rangeNote.textContent = message || (days ? '已选 ' + days + ' 天 · 最多 366 天' : '最多 366 天');
    };
    start.form.addEventListener('input', checkRange);
    window.addEventListener('pageshow', checkRange);
    checkRange();
  }

  const sections = Array.from(root.querySelectorAll('.rp-section'));
  const tabs = root.querySelectorAll('.rp-tabs a');
  function showSection() {
    if (!sections.length) return;
    const selected = sections.find(s => '#' + s.id === location.hash) || sections[0];
    sections.forEach(s => { s.hidden = s !== selected; });
    tabs.forEach(a => {
      if (a.hash === '#' + selected.id) a.setAttribute('aria-current', 'page');
      else a.removeAttribute('aria-current');
    });
    window.scheduleTableFit?.();
  }
  window.addEventListener('hashchange', showSection);
  showSection();
  root.querySelectorAll('a[href^="#"]').forEach(a => {
    a.addEventListener('click', event => {
      if (!sections.some(s => '#' + s.id === a.hash)) return;
      event.preventDefault();
      if (location.hash !== a.hash) history.pushState(null, '', a.hash);
      showSection();
      if (!a.closest('.rp-tabs')) root.querySelector('.rp-tabs').scrollIntoView({block:'start'});
    });
  });

  root.querySelectorAll('[data-save-day]').forEach(saveButton => {
    saveButton.addEventListener('click', async function () {
      var day = saveButton.getAttribute('data-date');
      if (!day) return;

      var ok = await confirmDialog({
        title: '按实时记录生成 ' + day + ' 的日报？',
        message: '写入当日数据库存档；统计有变化时保留旧版本。本次不发送消息。',
        okText: saveButton.textContent,
        danger: false
      });
      if (!ok) return;

      await withBusy(saveButton, async function () {
        try {
          var res = await fetchJSON('/api/v1/reports/run', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
            body: JSON.stringify({ date: day })
          }, 60000);

          if (res.status === 401) {
            // 会话过期：与概览页一致，带上 next 去登录，登录完回到这份日报
            location.href = '/login?next=' + encodeURIComponent(location.pathname + location.search);
            return;
          }

          if (!res.data.ok) {
            toast(res.data.error || '重新生成失败', 'error');
            return;
          }
          toast('日报存档已更新', 'success');
          setTimeout(function () { location.assign('/reports?day=' + day + '&version=' + res.data.revision); }, 700);
        } catch (err) {
          toast('请求失败：' + err.message, 'error');
        }
      }, '生成中…');
    });
  });
})();
