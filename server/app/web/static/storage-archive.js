/* 存储与归档页：执行归档前确认，并把年份带进提示。
 *
 * 为什么不像账号页那样用 form[data-confirm]：这个表单里有两个按钮，
 * 「校验归档」是只读的，不该被拦。确认只挂在执行按钮上，
 * 提交时仍走原生 formaction，后端路由与 CSRF 校验都不变。
 */
(function () {
  'use strict';

  var form = document.getElementById('archive-actions');
  if (!form) return;
  var runButton = form.querySelector('[data-archive-confirm]');
  var yearSelect = document.getElementById('archive-year');
  if (!runButton || !yearSelect) return;

  var confirmed = false;
  runButton.addEventListener('click', async function (event) {
    if (confirmed) return;
    event.preventDefault();
    var year = yearSelect.value;
    if (!year) return;
    var ok = await confirmDialog({
      title: '执行 ' + year + ' 年度归档？',
      message: '将复制该年度全部成功投稿的图片副本，并生成清单与数据库快照。'
        + '运行图片与录用记录不会被删除；已完成的批次只补未完成的文件。'
        + '数据量大时可能耗时较久，请勿重复点击。',
      okText: '开始归档',
      danger: false
    });
    if (!ok) return;
    confirmed = true;
    // requestSubmit 带上按钮自身的 name/value 与 formaction，
    // 直接 form.submit() 会丢掉 action=run 并落到表单默认地址
    if (form.requestSubmit) form.requestSubmit(runButton);
    else { confirmed = false; runButton.click(); }
  });
})();
