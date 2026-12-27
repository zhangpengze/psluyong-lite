(function() {
  'use strict';
  var THEME_KEY = 'psluyong-theme';
  var THEME_LABEL = { auto: '主题：跟随系统', light: '主题：浅色', dark: '主题：深色' };
  var THEME_NEXT = { auto: 'light', light: 'dark', dark: 'auto' };

  /* ---------- 主题 ---------- */
  function readTheme() {
    try {
      var saved = localStorage.getItem(THEME_KEY);
      if (saved === 'dark' || saved === 'light') return saved;
    } catch (e) { /* 隐私模式下 localStorage 可能抛错，退回系统偏好 */ }
    return 'auto';
  }

  function applyTheme(theme) {
    if (theme === 'auto') document.documentElement.removeAttribute('data-theme');
    else document.documentElement.setAttribute('data-theme', theme);
  }

  function syncThemeButton() {
    var btn = document.getElementById('theme-toggle');
    if (!btn) return;
    var theme = readTheme();
    var label = btn.querySelector('.theme-label');
    if (label) label.textContent = THEME_LABEL[theme];
    btn.title = THEME_LABEL[theme] + '，切换到' + THEME_LABEL[THEME_NEXT[theme]].split('：')[1];
    btn.setAttribute('aria-label', btn.title);
  }

  function suppressThemeTransitions() {
    var style = document.createElement('style');
    style.textContent = '*,*::before,*::after{transition:none !important}';
    document.head.appendChild(style);
    void document.documentElement.offsetHeight;
    var restore = function () { style.remove(); };
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(function () { requestAnimationFrame(restore); });
    } else {
      setTimeout(restore, 0);
    }
  }

  window.cycleTheme = function () {
    var next = THEME_NEXT[readTheme()];
    try { localStorage.setItem(THEME_KEY, next); } catch (e) { /* 忽略 */ }
    suppressThemeTransitions();
    applyTheme(next);
    syncThemeButton();
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', syncThemeButton);
  else syncThemeButton();
})();
