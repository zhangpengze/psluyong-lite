/* 登录页青音玻璃适配：只增强既有表单，不接管认证、校验和键盘逻辑。 */
(function () {
  'use strict';

  var api = window.QyinGlass;
  var root = document.documentElement;
  if (!api || api.version !== '3.0.0') return;

  var handles = [];

  function themeName() {
    var theme = root.getAttribute('data-theme');
    if (theme === 'light' || theme === 'dark') return theme;
    return 'auto';
  }

  function configure() {
    api.configure({
      theme: themeName(),
      quality: 'auto',
      reflection: 'soft',
      appearance: 'persistent',
      contentMotion: 'fixed'
    });
  }

  function add(handle) {
    if (handle) handles.push(handle);
  }

  function mount() {
    var card = document.getElementById('login-card');
    var submit = document.getElementById('login-submit');
    var fields = document.querySelectorAll('[data-login-input-surface]');
    if (!card || !submit || !fields.length) return;

    configure();
    add(api.surface(card, {
      material: .32,
      reflection: 'soft',
      clarity: .9,
      smoothing: .3,
      glint: true,
      contentMotion: 'fixed',
      interactive: false
    }));

    for (var i = 0; i < fields.length; i += 1) {
      add(api.surface(fields[i], {
        material: .2,
        reflection: 'subtle',
        clarity: .95,
        glint: false,
        contentMotion: 'fixed',
        interactive: false
      }));
    }

    add(api.button(submit, {
      material: .12,
      reflection: 'soft',
      appearance: 'persistent',
      contentMotion: 'subtle',
      wrapText: false,
      keepHostPaint: true,
      elasticity: .32
    }));

    root.classList.add('login-glass-ready');
  }

  function destroy() {
    for (var i = handles.length - 1; i >= 0; i -= 1) {
      try { handles[i].destroy(); } catch (error) { /* 页面卸载时保持静默 */ }
    }
    handles.length = 0;
    root.classList.remove('login-glass-ready');
  }

  var started = false;
  function start() {
    if (started) return;
    started = true;
    try {
      mount();
    } catch (error) {
      destroy();
      if (window.console && console.warn) console.warn('Qyin login glass disabled:', error);
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', start, { once: true });
  } else {
    start();
  }

  var observer = new MutationObserver(function () {
    if (!started) return;
    configure();
    api.refresh();
  });

  function watchTheme() {
    observer.observe(root, { attributes: true, attributeFilter: ['data-theme'] });
  }

  window.addEventListener('pagehide', function () {
    observer.disconnect();
    if (!started) return;
    destroy();
    started = false;
  });

  window.addEventListener('pageshow', function () {
    watchTheme();
    if (document.readyState !== 'loading') start();
  });

  watchTheme();
})();
