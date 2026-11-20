/* 登录页：密码显隐 + 内联校验（聚焦首个无效字段）+ 提交反馈 */
(function () {
  'use strict';

  var toggle = document.getElementById('pw-toggle');
  var pw = document.getElementById('password');
  var form = document.getElementById('login-form');
  var submit = document.getElementById('login-submit');
  var FIELD_IDS = ['username', 'password'];

  if (toggle && pw) {
    toggle.addEventListener('click', function () {
      var showing = pw.getAttribute('type') === 'text';
      pw.setAttribute('type', showing ? 'password' : 'text');
      toggle.textContent = showing ? '显示' : '隐藏';
      toggle.setAttribute('aria-pressed', showing ? 'false' : 'true');
      toggle.setAttribute('aria-label', showing ? '显示密码' : '隐藏密码');
      pw.focus();
    });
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
      else { msg.hidden = false; msg.textContent = input.validationMessage || '请填写此字段'; }
    }
    return valid;
  }

  if (form && submit) {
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
      submit.innerHTML = '';
      var spinner = document.createElement('span');
      spinner.className = 'spinner';
      submit.appendChild(spinner);
      submit.appendChild(document.createTextNode('登录中…'));
    });
  }
})();
