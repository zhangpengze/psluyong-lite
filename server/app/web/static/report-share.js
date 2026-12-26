/* 仅排版当前版本的公开摘要。所有图片与 PDF 在浏览器本地生成。 */
(function () {
  'use strict';
  const id = key => document.getElementById(key);
  const root = id('reports-root');
  if (!root) return;

  const company = id('rp-company').textContent.trim();
  const title = id('rp-title').textContent.trim();
  const stamp = id('rp-stamp').textContent.trim();
  const compare = id('rp-compare').textContent.trim();
  const lines = Array.from(id('rp-lines').querySelectorAll('p'), p => p.textContent);
  const text = [company, title, stamp, compare, '', ...lines].join('\n');

  function copyFallback() {
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.readOnly = true;
    ta.style.cssText = 'position:fixed;top:-9999px';
    document.body.appendChild(ta);
    try {
      ta.select();
      if (!document.execCommand('copy')) throw Error();
    } finally {
      ta.remove();
    }
  }

  id('copy-report').addEventListener('click', async () => {
    try {
      if (!navigator.clipboard || !window.isSecureContext) copyFallback();
      else await navigator.clipboard.writeText(text).catch(copyFallback);
      toast('已复制报表摘要', 'success');
    } catch {
      const selection = window.getSelection();
      selection.selectAllChildren(id('rp-lines'));
      toast('请手动复制已选中的摘要', 'error');
    }
  });
  id('rp-print').addEventListener('click', () => window.print());

  async function drawSummary() {
    const canvas = document.createElement('canvas');
    canvas.width = 1200;
    const ctx = canvas.getContext('2d');
    const font = (size, weight) => weight+' '+size+'px "Microsoft YaHei", "PingFang SC", sans-serif';
    const rows = [];
    let y = 180;
    // 逐字按实际字体测宽，长代理名与长期刊名换行后再决定画布高度。
    function paragraph(value, size, weight, color, gap) {
      ctx.font = font(size, weight);
      let row = '';
      for (const char of value) {
        if (ctx.measureText(row + char).width > 1050) {
          rows.push([row, y, ctx.font, color]);
          y += Math.ceil(size * 1.55);
          row = '';
        }
        row += char;
      }
      rows.push([row, y, ctx.font, color]);
      y += Math.ceil(size * 1.55) + gap;
    }
    paragraph(title, 48, 700, '#112341', 8);
    paragraph(stamp, 28, 400, '#51647d', 4);
    paragraph(compare, 28, 400, '#51647d', 38);
    lines.forEach((s, i) => paragraph(s, 34, i ? 400 : 700, i ? '#233552' : '#184dae', 22));
    canvas.height = y + 112;
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = '#122139';
    ctx.fillRect(0, 0, canvas.width, 130);
    ctx.textBaseline = 'top';
    ctx.font = font(34, 600);
    ctx.fillStyle = '#ffffff';
    const icon = id('rp-icon');
    try {
      await icon.decode();
      ctx.drawImage(icon, 68, 34, 62, 62);
    } catch { /* 图标不可用时仍导出公司全称 */ }
    ctx.fillText(company, 156, 47);
    for (const [row, h, face, color] of rows) {
      ctx.font = face;
      ctx.fillStyle = color;
      ctx.fillText(row, 70, h);
    }
    ctx.font = font(24, 400);
    ctx.fillStyle = '#51647d';
    ctx.fillText('期刊数据分析系统    /    投稿统计，按工作日期汇总', 70, y+22);
    return canvas;
  }

  function pixels(canvas, type) {
    return new Promise((resolve, reject) => canvas.toBlob(blob => {
      if (blob && blob.type === type) resolve(blob);
      else reject(Error('浏览器不支持此格式'));
    }, type, 0.96));
  }

  // 单页 PDF 直接嵌入本地渲染的 JPEG，不依赖 NAS 中文字体。
  async function pdf(canvas) {
    const jpg = await pixels(canvas, 'image/jpeg');
    const width = 595, height = Math.max(842, Math.ceil(523 * canvas.height / canvas.width) + 72);
    const h = Math.round(523 * canvas.height / canvas.width);
    const draw = 'q\n523 0 0 '+h+' 36 '+(height-h-36)+' cm\n/I Do\nQ\n';
    const parts = [], offsets = [];
    let size = 0;
    function write(value) {
      parts.push(value);
      size += typeof value === 'string' ? value.length : value.size;
    }
    function object(n, data, stream) {
      offsets.push(size);
      write(n+' 0 obj\n<< '+data+' >>\n');
      if (stream) { write('stream\n'); write(stream); write('\nendstream\n'); }
      write('endobj\n');
    }
    write('%PDF-1.4\n');
    object(1, '/Type /Catalog /Pages 2 0 R');
    object(2, '/Type /Pages /Kids [3 0 R] /Count 1');
    object(3, '/Type /Page /Parent 2 0 R /MediaBox [0 0 '+width+' '+height+'] /Resources << /XObject << /I 4 0 R >> >> /Contents 5 0 R');
    object(4, '/Type /XObject /Subtype /Image /Width '+canvas.width+' /Height '+canvas.height+
           ' /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length '+jpg.size, jpg);
    object(5, '/Length '+draw.length, draw);
    const xref = size;
    write('xref\n0 6\n0000000000 65535 f \n');
    for (const pos of offsets) write(String(pos).padStart(10, '0')+' 00000 n \n');
    write('trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n'+xref+'\n%%EOF\n');
    return new Blob(parts, {type:'application/pdf'});
  }

  for (const format of ['image', 'pdf']) {
    const btn = id('rp-'+format);
    btn.addEventListener('click', () => withBusy(btn, async () => {
      try {
        const canvas = await drawSummary();
        const blob = format === 'pdf' ? await pdf(canvas) : await pixels(canvas, 'image/png');
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = root.dataset.filename + '_摘要.' + (format === 'pdf' ? 'pdf' : 'png');
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(a.href), 30000);
      } catch {
        toast('导出失败，请使用打印功能另存为 PDF', 'error');
      }
    }, '生成中…'));
  }
})();
