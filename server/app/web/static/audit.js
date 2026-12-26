(() => {
  'use strict';
  const buttons = document.querySelectorAll('.audit-detail-toggle');
  buttons.forEach(button => {
    button.addEventListener('click', () => {
      const row = button.closest('tr');
      const detail = row?.nextElementSibling;
      if (!detail?.classList.contains('audit-mobile-detail')) return;
      const opening = detail.hidden;
      detail.hidden = !opening;
      button.setAttribute('aria-expanded', String(opening));
      button.textContent = opening ? '收起' : '查看';
    });
  });
  window.addEventListener('pageshow', () => {
    document.querySelectorAll('.audit-mobile-detail').forEach(detail => { detail.hidden = true; });
    buttons.forEach(button => {
      button.setAttribute('aria-expanded', 'false');
      button.textContent = '查看';
    });
  });
})();
