/* 登录页：密码显隐 + 内联校验（聚焦首个无效字段）+ 提交反馈 */
(function () {
  'use strict';

  var loginPage = document.querySelector('.login-wrap.sign-in');

  // 未启用青音运行库时保留原有追光；login-glass-ready 存在时由青音接管。
  if (loginPage && window.matchMedia && window.matchMedia('(pointer: fine)').matches &&
      !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    loginPage.addEventListener('pointermove', function (event) {
      if (document.documentElement.classList.contains('login-glass-ready') ||
          document.documentElement.getAttribute('data-login-variant') !== 'editor-liquid') return;
      var rect = loginPage.getBoundingClientRect();
      var x = Math.max(0, Math.min(100, ((event.clientX - rect.left) / rect.width) * 100));
      var y = Math.max(0, Math.min(100, ((event.clientY - rect.top) / rect.height) * 100));
      var shiftX = Math.max(-2.5, Math.min(2.5, ((event.clientX - rect.left - rect.width / 2) / rect.width) * 5));
      var shiftY = Math.max(-2.5, Math.min(2.5, ((event.clientY - rect.top - rect.height / 2) / rect.height) * -5));
      document.documentElement.style.setProperty('--lg-light-x', x.toFixed(1) + '%');
      document.documentElement.style.setProperty('--lg-light-y', y.toFixed(1) + '%');
      document.documentElement.style.setProperty('--lg-shift-x', shiftX.toFixed(2) + 'px');
      document.documentElement.style.setProperty('--lg-shift-y', shiftY.toFixed(2) + 'px');
    });
    loginPage.addEventListener('pointerleave', function () {
      if (document.documentElement.classList.contains('login-glass-ready')) return;
      document.documentElement.style.setProperty('--lg-light-x', '50%');
      document.documentElement.style.setProperty('--lg-light-y', '18%');
      document.documentElement.style.setProperty('--lg-shift-x', '0px');
      document.documentElement.style.setProperty('--lg-shift-y', '0px');
    });
  }

  var toggle = document.getElementById('pw-toggle');
  var pw = document.getElementById('password');
  var form = document.getElementById('login-form');
  var submit = document.getElementById('login-submit');
  var FIELD_IDS = ['username', 'password'];
  var mode = document.getElementById('mode');
  var system = window.matchMedia('(prefers-color-scheme: dark)');
  var root = document.documentElement;
  mode.value = root.dataset.preference;
  function updateTheme() {
    root.dataset.theme = mode.value === 'auto' ? (system.matches ? 'dark' : 'light') : mode.value;
  }
  mode.addEventListener('change', function () {
    updateTheme();
    try { localStorage.setItem('psluyong-theme', mode.value); } catch (e) {}
  });
  system.addEventListener('change', updateTheme);

  if (toggle && pw) {
    toggle.addEventListener('click', function () {
      var showing = pw.getAttribute('type') === 'text';
      pw.setAttribute('type', showing ? 'password' : 'text');
      toggle.title = showing ? '显示密码' : '隐藏密码';
      toggle.setAttribute('aria-pressed', showing ? 'false' : 'true');
      toggle.setAttribute('aria-label', showing ? '显示密码' : '隐藏密码');
      pw.focus();
    });
    var caps = document.getElementById('caps');
    function showCaps(event) { caps.hidden = !event.getModifierState('CapsLock'); }
    pw.addEventListener('keydown', showCaps);
    pw.addEventListener('keyup', showCaps);
    pw.addEventListener('blur', function () { caps.hidden = true; });
  }

  function fieldError(input) {
    return document.getElementById(input.id + '-msg');
  }
  // 校验单个字段并同步内联错误 / aria-invalid；返回是否有效
  function validateField(input) {
    var msg = fieldError(input);
    var valid = input.checkValidity();
    input.setAttribute('aria-invalid', valid ? 'false' : 'true');
    if (msg) {
      if (valid) { msg.hidden = true; msg.textContent = ''; }
      else { msg.hidden = false; msg.textContent = input.placeholder; }
    }
    return valid;
  }

  if (form && submit) {
    var submitLabel = submit.querySelector('[data-qg-glyph]');
    var originalText = submitLabel ? submitLabel.textContent : submit.textContent;
    function setSubmitText(text) {
      if (submitLabel) submitLabel.textContent = text;
      else submit.textContent = text;
    }

    window.addEventListener('pageshow', function () {
      if (!submit.hasAttribute('aria-busy')) return;
      submit.disabled = false;
      submit.removeAttribute('aria-busy');
      setSubmitText(originalText);
    });
    // 边输入边清掉该字段的错误态
    form.addEventListener('input', function (e) {
      var t = e.target;
      if (t && t.id && FIELD_IDS.indexOf(t.id) !== -1) validateField(t);
    });

    form.addEventListener('submit', function (e) {
      var firstInvalid = null;
      var allValid = true;
      for (var i = 0; i < FIELD_IDS.length; i++) {
        var el = document.getElementById(FIELD_IDS[i]);
        if (!el) continue;
        if (!validateField(el)) {
          allValid = false;
          if (!firstInvalid) firstInvalid = el;
        }
      }
      form.classList.toggle('was-validated', !allValid);
      if (!allValid) {
        e.preventDefault();
        if (firstInvalid) firstInvalid.focus();
        return;
      }
      // 校验通过才进入"登录中"态，避免转圈但没提交
      submit.disabled = true;
      submit.setAttribute('aria-busy', 'true');
      if (submitLabel) {
        submitLabel.textContent = '';
        var spinner = document.createElement('span');
        spinner.className = 'spinner';
        submitLabel.appendChild(spinner);
        submitLabel.appendChild(document.createTextNode('登录中…'));
        return;
      }
      submit.innerHTML = '';
      var spinner = document.createElement('span');
      spinner.className = 'spinner';
      submit.appendChild(spinner);
      submit.appendChild(document.createTextNode('登录中…'));
    });
  }
})();
