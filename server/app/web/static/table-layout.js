(function () {
  'use strict';
  /* ---------- 宽表横向滚动提示 ----------
     只在内容真的溢出时给容器加 has-left / has-right，
     边缘内阴影由 CSS 画；滚到哪头就收起哪头，不误导。
     同时把紧邻的 .scroll-hint 也点亮：桌面端折叠断点之上若仍溢出
     （比如用户调大了系统字号），不能只靠内阴影——那看不清也说不清。 */
  function syncTableHints() {
    var wraps = document.querySelectorAll('.table-wrap');
    for (var i = 0; i < wraps.length; i++) {
      var w = wraps[i];
      // 用表格实际布局宽度判断，而不是容器的 scrollWidth：table 的 scrollWidth
      // 会把各列 min-content 也算进去，明明放得下也会多报十几像素，
      // 结果就是不该出现提示的地方出现提示、还能空滚一小段。
      var table = w.querySelector('table');
      var contentW = table ? table.offsetWidth : w.scrollWidth;
      var over = contentW - w.clientWidth > 2;
      w.classList.toggle('is-scrollable', over);
      w.classList.toggle('has-left', over && w.scrollLeft > 1);
      w.classList.toggle('has-right', over && w.scrollLeft + w.clientWidth < contentW - 2);

      // 提示条：模板里紧挨在容器前面。默认隐藏，只有真溢出才点亮，
      // 免得每张表都无端多出一行字；≤760px 时文案切换为“左右滑动”。
      var hint = w.previousElementSibling;
      if (hint && hint.classList && hint.classList.contains('scroll-hint')) {
        hint.classList.toggle('is-scrollable', over);
      }
    }
  }
  window.syncTableHints = syncTableHints;

  /* ---------- 表格容器限高：横向滚动条必须落在首屏 ----------
     CSS 里写的是 max-height: calc(100vh - 150px)，但 150px 只是拍脑袋的
     估算——记录页页头 + 筛选卡在 1024 下真实占掉 354px，容器底部仍停在
     972px 处，横向滚动条照样在首屏之外（实测 bottom 甚至到过 1750px）。
     这里按容器真实位置算剩余高度，把「表头 + 横向滚动条」一起拉进视口。 */
  // 低于这个高度就没法用了（也只能放得下一两行），宁可让它超出视口
  var MIN_TABLE_H = 240;

  // 容器底部之下还压着多少东西：分页条 + 卡片下内边距 + 主区下内边距。
  // 这三个都是与容器自身高度无关的定值，可以直接量出来。
  // 原来这里写死 44（只按分页条估），容器底就停在分页条上沿，
  // 卡片和主区的底部内边距全落到视口外 —— 于是「页面能滚 + 盒子内也能滚」。
  function belowHeight(w) {
    var h = 0;
    var pager = w.nextElementSibling;
    if (pager && pager.classList && pager.classList.contains('pager')) {
      var pcs = window.getComputedStyle(pager);
      h += pager.offsetHeight;
      h += parseFloat(pcs.marginTop) || 0;
      h += parseFloat(pcs.marginBottom) || 0;
    }
    var card = w.parentElement;
    if (card) h += parseFloat(window.getComputedStyle(card).paddingBottom) || 0;
    var main = w.closest ? w.closest('.main') : null;
    if (main) h += parseFloat(window.getComputedStyle(main).paddingBottom) || 0;
    return h;
  }

  // 这张表在页面很靠下的位置、与上面内容没有共享“首屏”关系，
  // 由 CSS 给它固定上限（#partner-table-box .table-wrap），不参与按视口计算。
  function isViewportCapped(w) {
    return !!(w.closest && w.closest('#partner-table-box'));
  }

  function fitTableHeight() {
    var wraps = document.querySelectorAll('.table-wrap');
    // 窄屏不做限高：手机上套两层纵向滚动比"滚动条在下面"更难受
    var desktop = !window.matchMedia || window.matchMedia('(min-width: 761px)').matches;
    for (var i = 0; i < wraps.length; i++) {
      var w = wraps[i];
      if (!desktop) { w.style.maxHeight = ''; continue; }
      // 回收站是用户主动点开的折叠区、行数不可控，且它自己的 420px 上限
      // （.gone-box .table-wrap）是刻意设计的：一展开就占满屏并不是改进。
      if (w.closest('.gone-box')) continue;
      if (isViewportCapped(w)) continue;

      // 【高度跳变】先把 top 拿到手，已滑出视口上沿就直接跳过。
      // 以前是先把 maxHeight 清空再取 top：用户滚到表格中段时 top<0 被钳成 0，
      // avail 变成 innerHeight-100（凭空比真实剩余空间大），展开详情那一瞬
      // 表格会先变高再缩回去。这里不再改已有限高，保留上一轮算好的值。
      var top = w.getBoundingClientRect().top;
      if (top <= 0) continue;

      var avail = Math.min(
        window.innerHeight - 100,
        window.innerHeight - top - belowHeight(w)
      );
      // scrollHeight 是内容高，不受 max-height 影响，所以不必先清内联值再量。
      // 向下取整：top 是小数时用 round 可能多出 1px，正好把页面顶出滚动条。
      var needFit = avail >= MIN_TABLE_H && w.scrollHeight > avail;
      w.style.maxHeight = needFit ? Math.floor(avail) + 'px' : '';
    }
  }
  window.fitTableHeight = fitTableHeight;

  var hintTick = false;
  function scheduleTableHints() {
    if (hintTick) return;
    hintTick = true;
    requestAnimationFrame(function () { hintTick = false; syncTableHints(); });
  }

  // 限高只在尺寸/结构变化时重算：跟着滚动事件重算会让表格高度随页面滚动
  // 一路伸缩（往下滚一点就能多显示几行，视觉上很跳），没必要。
  var fitTick = false;
  function scheduleTableFit() {
    if (fitTick) return;
    fitTick = true;
    requestAnimationFrame(function () {
      fitTick = false;
      fitTableHeight();
      syncTableHints();  // 高度变了，可视宽也跟着变，提示得重算
    });
  }
  window.scheduleTableFit = scheduleTableFit;

  // 捕获阶段接住所有滚动容器（表格自己滚的时候也算）
  document.addEventListener('scroll', scheduleTableHints, true);
  window.addEventListener('resize', scheduleTableFit);
  // 字体 / 系统缩放也会改变页头高度（resize 不一定触发）。
  // 用视口尺寸做去重：限高本身会改文档高度，不去重就是死循环。
  var lastVp = window.innerWidth + 'x' + window.innerHeight;
  if (window.ResizeObserver) {
    new ResizeObserver(function () {
      var vp = window.innerWidth + 'x' + window.innerHeight;
      if (vp === lastVp) return;
      lastVp = vp;
      scheduleTableFit();
    }).observe(document.documentElement);
  }

  // 只在变动真的触及表格容器时才排程重算：toast / 灯箱 / 主题切换等无关 DOM
  // 变动不再触发测量，省掉无意义的 rAF。表格本身可能被轮询整体替换（数据概览），
  // 所以观察稳定的 body 子树、按是否触及 .table-wrap 过滤，而不是直接绑表格节点。
  function nodeInTable(el) {
    return !!(el && el.nodeType === 1 && el.closest && el.closest('.table-wrap'));
  }
  function listHasTable(list) {
    if (!list) return false;
    for (var j = 0; j < list.length; j++) {
      var n = list[j];
      if (n.nodeType !== 1) continue;
      if (n.classList && n.classList.contains('table-wrap')) return true;
      if (n.querySelector && n.querySelector('.table-wrap')) return true;
    }
    return false;
  }
  function mutationTouchesTable(mutations) {
    for (var i = 0; i < mutations.length; i++) {
      var m = mutations[i];
      if (nodeInTable(m.target) || listHasTable(m.addedNodes) || listHasTable(m.removedNodes)) return true;
    }
    return false;
  }
  // 表格内容会被轮询/详情展开替换，DOM 变了也要重算
  if (window.MutationObserver) {
    new MutationObserver(function (mutations) {
      if (mutationTouchesTable(mutations)) scheduleTableFit();
    }).observe(document.body || document.documentElement, {
      childList: true,
      subtree: true
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () {
      fitTableHeight();
      syncTableHints();
    });
  } else {
    fitTableHeight();
    syncTableHints();
  }
})();
