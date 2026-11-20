/* 数据概览页（核心）：时间范围切换、数据加载、30 秒轮询、事件绑定。
 *
 * 拆分说明：渲染逻辑（片段替换、伙伴行展开、TOP5 定位）在
 * dashboard-render.js，本文件是状态与轮询的宿主。两边经
 * window.__dashboardPage 共享状态——无打包器的原生 JS，按
 * dashboard.js → dashboard-render.js 顺序引入；脚本同步执行完
 * 才会有事件与轮询触发，双方互调在调用期解析，顺序无隐患。
 *
 * 首屏由服务端渲染（dashboard.html 里 Jinja 直出 panels 的片段），
 * 本文件只做三件事：
 *   1. 切范围 / 刷新时调 /api/v1/stats/overview，交给渲染端原地替换
 *   2. 30 秒轮询：页面不可见时跳过，可见且过期立即补一次；连续失败 3 次才提示
 *   3. 事件绑定：区间 chip / 自定义日期 / 刷新 / 行展开 / TOP5 / 后退前进
 */
(function () {
  'use strict';

  var root = document.getElementById('dashboard-root');
  if (!root) return;

  // 与 dashboard-render.js 的共享挂载点：渲染端往这挂 apply/jumpToPartner/toggleRow
  var D = (window.__dashboardPage = {
    root: root,
    current: null,   // 最近一次成功的数据（渲染端写入，回滚时读取）
    showAll: false   // 伙伴表是否已展开全部（带上 limit=0 轮询）
  });

  var POLL_MS = 30000;
  var chips = Array.prototype.slice.call(document.querySelectorAll('#range-bar .chip[data-range]'));
  var customStart = document.getElementById('custom-start');
  var customEnd = document.getElementById('custom-end');
  var customApply = document.getElementById('custom-apply');
  var rangeError = document.getElementById('range-error');
  var refreshBtn = document.getElementById('refresh-btn');

  var inflightP = null;   // 进行中的请求（共享引用）：轮询与手动加载互斥，也不会自旋
  var inflightUrl = '';   // 进行中请求对应的区间（判断切档后是否要补拉）
  var fails = 0;
  var lastOkAt = 0;
  var timer = null;

  function state() {
    return { range: root.dataset.range, start: root.dataset.start, end: root.dataset.end };
  }

  function overviewUrl() {
    var s = state();
    var q = 'range=' + encodeURIComponent(s.range);
    if (s.range === 'custom') q += '&start=' + encodeURIComponent(s.start) + '&end=' + encodeURIComponent(s.end);
    if (D.showAll) q += '&limit=0';
    return '/api/v1/stats/overview?' + q;
  }

  function exportUrl() {
    var s = state();
    var q = 'range=' + encodeURIComponent(s.range);
    if (s.range === 'custom') q += '&start=' + encodeURIComponent(s.start) + '&end=' + encodeURIComponent(s.end);
    return '/api/v1/stats/overview/export?' + q;
  }

  function showError(msg) {
    if (!rangeError) return;
    rangeError.textContent = msg || '';
    rangeError.hidden = !msg;
  }

  function syncChips() {
    var preset = state().range;
    chips.forEach(function (chip) {
      var on = chip.dataset.range === preset;
      chip.classList.toggle('active', on);
      chip.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }

  function localToday() {
    var d = new Date();
    var p = function (n) { return String(n).padStart(2, '0'); };
    return d.getFullYear() + '-' + p(d.getMonth() + 1) + '-' + p(d.getDate());
  }

  /* ---------- 数据 ---------- */
  // 服务端拒了区间（400）时回滚到上一次成功的区间：
  // 否则 chip 指着一个没有数据的档，轮询还会每 30 秒 400 一次。
  function revertState() {
    if (!D.current) return;
    root.dataset.range = D.current.range.preset;
    root.dataset.start = D.current.range.start;
    root.dataset.end = D.current.range.end;
    syncChips();
    history.replaceState(null, '', rangeUrl());
  }

  function load(manual) {
    // 共享 in-flight：并发调用拿到同一个 Promise，等待真实完成，
    // 而不是立刻 resolve——jumpToPartner 的补拉依赖"表真的刷新过了"。
    // 若正在进行的是旧区间（刚切档撞上轮询），完成后再按新区间补拉一次。
    if (inflightP) {
      // 撞上的可能是旧区间：等它落地后按当前区间再拉一次
      return inflightP.then(function () {
        return overviewUrl() !== inflightUrl ? load(manual) : undefined;
      });
    }
    inflightUrl = overviewUrl();
    var requested = inflightUrl;
    var p = fetchJSON(requested, {}, 15000).then(function (res) {
      if (res.status === 401) {
        // 会话过期：与其每 30 秒报一次"加载失败"，不如此刻直接去登录页；
        // 带上 next，登录后回到当前区间，不用重新点一遍
        location.href = '/login?next=' + encodeURIComponent(location.pathname + location.search);
        return;
      }
      if (!res.data || !res.data.ok) {
        var msg = (res.data && res.data.error) || '加载失败';
        if (res.status >= 400 && res.status < 500) {
          // 区间非法（超 90 天、结束早于开始等）：回滚并把原因显示出来。
          // 回滚后把 inflightUrl 对齐到回滚后的区间，收尾时就不会再自动补拉——
          // 补拉成功会调 apply() 把这条错误提示冲掉，用户根本看不到原因。
          revertState();
          inflightUrl = overviewUrl();
          showError(msg);
        }
        throw new Error(msg);
      }
      D.apply(res.data);
      fails = 0;
      lastOkAt = Date.now();
    }).catch(function (err) {
      fails++;
      if (fails >= 3) {
        toast('数据更新失败，显示的是上次成功加载的数据', 'error');
        fails = 0;
      }
      if (manual) showError(err.message || '加载失败');
    }).then(function () {
      inflightP = null;
      // 收尾时区间又被改过（切档/后退撞上请求）：立刻按当前区间补拉
      if (overviewUrl() !== inflightUrl) {
        var again = load(manual);
        return again;
      }
    });
    inflightP = p;
    return p;
  }

  function rangeUrl() {
    var s = state();
    if (s.range === 'custom') {
      return '?range=custom&start=' + encodeURIComponent(s.start) + '&end=' + encodeURIComponent(s.end);
    }
    return '?range=' + encodeURIComponent(s.range);
  }

  function setRange(preset, start, end) {
    root.dataset.range = preset;
    root.dataset.start = start || '';
    root.dataset.end = end || '';
    syncChips();
    // 地址栏同步：当前视图可收藏、可分享，浏览器后退能回到上一个区间
    history.pushState(null, '', rangeUrl());
    load(false);
    restartTimer();
  }

  function restartTimer() {
    if (timer) clearInterval(timer);
    timer = setInterval(function () {
      if (document.hidden || inflightP) return;
      if (Date.now() - lastOkAt < POLL_MS - 2000) return;  // 刚加载过就跳过一次
      load(false);
    }, POLL_MS);
  }

  // 供 dashboard-render.js 调用（渲染端只反向依赖这几个）
  D.overviewUrl = overviewUrl;
  D.exportUrl = exportUrl;
  D.showError = showError;
  D.syncChips = syncChips;
  D.load = load;

  /* ---------- 事件 ---------- */
  chips.forEach(function (chip) {
    chip.addEventListener('click', function () {
      showError('');
      setRange(chip.dataset.range);
    });
  });

  if (customApply) {
    customApply.addEventListener('click', function () {
      var s = customStart.value;
      var e = customEnd.value;
      if (!s || !e) {
        showError('请先选择完整的开始和结束日期');
        return;
      }
      if (s > e) {
        showError('开始日期不能晚于结束日期');
        return;
      }
      showError('');
      setRange('custom', s, e);
    });
  }

  if (refreshBtn) {
    refreshBtn.addEventListener('click', function () {
      withBusy(refreshBtn, function () { return load(true); }, '刷新中');
    });
  }

  document.addEventListener('click', function (e) {
    var more = e.target.closest('#show-more-partners');
    if (more) {
      D.showAll = true;  // 之后轮询也带 limit=0，不再缩回去
      load(true);
      return;
    }
    var top = e.target.closest('.top-row');
    if (top) {
      D.jumpToPartner(top.dataset.partner);
      return;
    }
    // 首列的展开按钮：aria-expanded 挂在它身上，点击只切换这一行
    var toggle = e.target.closest('[data-toggle-partner]');
    if (toggle) {
      var owner = toggle.closest('tr.partner-row');
      if (owner) D.toggleRow(owner);
      return;
    }
    var row = e.target.closest('tr.partner-row');
    if (row && !e.target.closest('a, button')) D.toggleRow(row);
  });

  // 键盘：TOP5 行本身是 role=button + tabindex=0；伙伴行改用首列按钮，原生 Enter/空格即可
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    var top = e.target.closest && e.target.closest('.top-row');
    if (!top) return;
    e.preventDefault();
    D.jumpToPartner(top.dataset.partner);
  });

  // 页面重新可见时，若距上次成功加载已超过一个轮询周期，立即补一次
  document.addEventListener('visibilitychange', function () {
    if (!document.hidden && Date.now() - lastOkAt > POLL_MS) load(false);
  });

  // 后退 / 前进：按地址栏里的区间重新加载（popstate 不重新请求页面）
  window.addEventListener('popstate', function () {
    var params = new URLSearchParams(location.search);
    root.dataset.range = params.get('range') || '7d';
    root.dataset.start = params.get('start') || '';
    root.dataset.end = params.get('end') || '';
    if (root.dataset.range === 'custom' && customStart && customEnd) {
      customStart.value = root.dataset.start;
      customEnd.value = root.dataset.end;
    }
    showError('');  // 清掉上一个区间残留的错误提示，别让它挂在新区间头上
    load(false);
  });

  /* ---------- 初始化 ---------- */
  if (customStart && customEnd) {
    customStart.max = localToday();
    customEnd.max = localToday();
    // 两个日期框互相约束：选了结束日期，开始日期就点不到更晚的日子，
    // 不必等点「应用」才被错误提示打回来
    customStart.addEventListener('change', function () {
      customEnd.min = customStart.value || '';
    });
    customEnd.addEventListener('change', function () {
      customStart.max = customEnd.value || localToday();
    });
    if (customStart.value) customEnd.min = customStart.value;
    if (customEnd.value) customStart.max = customEnd.value;
  }
  restartTimer();
})();
