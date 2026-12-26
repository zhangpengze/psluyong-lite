/* 代理趋势图与代理对比图的逐日读数。
 *
 * 两张图都为每一天生成了一个透明命中圆（data-readout="日期 · N 条"），
 * 但一直没有消费方：鼠标划过没有任何反馈，键盘也读不到具体某天。
 * 这里统一接管：指针按最近横坐标取值，键盘用左右方向键逐日移动，
 * 读数同时写进可见浮层和 aria-valuetext，读屏与鼠标看到的是同一句话。
 */
(function () {
  'use strict';

  function install(svg) {
    var dots = Array.prototype.slice.call(svg.querySelectorAll('[data-readout]'));
    if (!dots.length) return;
    // 命中圆只有 r=4，手指和鼠标都很难精确点中：整张图接管指针，
    // 按横坐标就近取一天，与首页趋势图 (acceptance-charts.js) 的手感一致。
    // 浮层插在图后面，定位基准就是图自身的盒子：卡片里还有标题和图例，
    // 拿卡片当基准会让 top 受它们高度影响；额外包一层容器又会打断
    // .directory .comparison 这类直接作用在 svg 上的宽度约束。
    var host = svg.parentNode;
    host.classList.add('trend-readout-host');
    var tip = document.createElement('output');
    tip.className = 'trend-readout';
    tip.hidden = true;
    host.insertBefore(tip, svg.nextSibling);

    var index = dots.length - 1;
    svg.setAttribute('tabindex', '0');
    // 模板里原本是 role="img"（整图一句 aria-label）。改成 slider 后
    // 逐日数值才有语义，aria-label 保留为图名，读屏念「图名 + 当前读数」。
    svg.setAttribute('role', 'slider');
    svg.setAttribute('aria-valuemin', '1');
    svg.setAttribute('aria-valuemax', String(dots.length));
    svg.setAttribute('aria-orientation', 'horizontal');

    // viewBox 与元素尺寸不等比时（preserveAspectRatio 留白），按 rect 线性换算
    // 会偏移半格。用 CTM 做真实坐标变换，鼠标落点与浮层位置都精确对齐。
    function toLocal(event) {
      var ctm = svg.getScreenCTM();
      if (!ctm) return null;
      return new DOMPoint(event.clientX, event.clientY).matrixTransform(ctm.inverse());
    }

    function show(next, visible) {
      index = Math.max(0, Math.min(dots.length - 1, next));
      var dot = dots[index];
      var text = dot.getAttribute('data-readout') || '';
      tip.textContent = text;
      tip.hidden = !visible;
      svg.setAttribute('aria-valuenow', String(index + 1));
      svg.setAttribute('aria-valuetext', text);
      dots.forEach(function (item) { item.classList.remove('is-active'); });
      if (!visible) return;
      dot.classList.add('is-active');
      var ctm = svg.getScreenCTM();
      if (!ctm) return;
      var box = svg.getBoundingClientRect();
      var point = new DOMPoint(
        Number(dot.getAttribute('cx')) || 0,
        Number(dot.getAttribute('cy')) || 0
      ).matrixTransform(ctm);
      var left = point.x - box.left;
      var top = point.y - box.top;
      // 绝对定位的自适应宽度只算到「left 至容器右边缘」，靠右的数据点会把
      // 浮层挤成一条竖排细柱（手机上实测 36px 宽 284px 高）。先显式定宽：
      // 上限取图宽（保证浮层永远放得进图里），短文本再按实际排版收窄。
      var limit = Math.max(80, Math.min(280, Math.floor(box.width)));
      tip.style.width = limit + 'px';
      tip.style.left = Math.round(left) + 'px';
      tip.style.top = Math.round(top) + 'px';
      // offsetWidth - clientWidth 是左右边框；内边距单独取，两者都要计入总宽。
      var style = getComputedStyle(tip);
      var frame = tip.offsetWidth - tip.clientWidth +
        parseFloat(style.paddingLeft) + parseFloat(style.paddingRight);
      var range = document.createRange();
      range.selectNodeContents(tip);
      var textWidth = range.getBoundingClientRect().width;
      range.detach();
      tip.style.width = Math.min(limit, Math.ceil(textWidth + frame)) + 'px';
      var width = tip.offsetWidth;
      var height = tip.offsetHeight;
      // 居中悬在数据点上方，横向按图的盒子收边，浮层不会超出图所在的卡片。
      var x = Math.min(Math.max(left - width / 2, 0), Math.max(0, box.width - width));
      tip.style.left = Math.round(x) + 'px';
      // 窄屏的图很扁（手机上只有 108px 高），浮层挂上方会压住卡片标题，
      // 一律放到图下方；宽屏仍优先上方，只有贴近顶部时才翻下来。
      tip.classList.toggle('is-below', box.height < 160 || top < height + 12);
    }

    function nearest(event) {
      var local = toLocal(event);
      if (!local) return index;
      var best = 0;
      var distance = Infinity;
      dots.forEach(function (dot, i) {
        var d = Math.abs((Number(dot.getAttribute('cx')) || 0) - local.x);
        if (d < distance) { distance = d; best = i; }
      });
      return best;
    }

    svg.addEventListener('pointermove', function (event) { show(nearest(event), true); });
    svg.addEventListener('pointerdown', function (event) { show(nearest(event), true); });
    svg.addEventListener('pointerleave', function (event) {
      if (event.pointerType !== 'touch') show(index, false);
    });
    svg.addEventListener('focus', function () { show(index, true); });
    svg.addEventListener('blur', function () { show(index, false); });
    svg.addEventListener('keydown', function (event) {
      var steps = {
        ArrowLeft: index - 1, ArrowDown: index - 1,
        ArrowRight: index + 1, ArrowUp: index + 1,
        Home: 0, End: dots.length - 1,
      };
      if (event.key === 'Escape') { show(index, false); return; }
      if (!Object.prototype.hasOwnProperty.call(steps, event.key)) return;
      event.preventDefault();
      show(steps[event.key], true);
    });
    show(index, false);
  }

  document.querySelectorAll('svg.trend-svg, svg.comparison').forEach(install);
})();
