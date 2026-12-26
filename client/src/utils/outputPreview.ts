import type { ClientConfig } from '../api/types'

export function sampleFilename(rule: string) {
  return rule === 'author' ? '李四.jpg' : '李四_初中语文阅读教学研究.jpg'
}

/**
 * 备份目录的分类段：与 sidecar output_backup._segment 的兜底名保持一致。
 * 员工没填合作代理/期刊时，真实落盘用的就是这两个名字，预览不能另编一套。
 */
const PARTNER_FALLBACK = '未填写合作代理'
const JOURNAL_FALLBACK = '未填写期刊'

export function samplePaths(
  form: ClientConfig,
  filename: string,
  date = new Date(),
  sample?: { partner?: string; journal?: string },
) {
  const pad = (n: number) => String(n).padStart(2, '0')
  const join = (dir: string, ...parts: string[]) =>
    [dir.trim().replace(/\//g, '\\').replace(/\\+$/, ''), ...parts].join('\\')
  // 文件名里的非法字符会被替换成下划线（见 _segment），预览按同一规则显示，
  // 否则员工照预览去资源管理器里找目录会找不到。
  const segment = (value: string | undefined, fallback: string) =>
    (value ?? '').trim().replace(/[<>:"/\\|?*\u0000-\u001f]/g, '_').replace(/^[. ]+|[. ]+$/g, '').slice(0, 100)
      .replace(/[. ]+$/, '') || fallback
  return {
    output: form.output_dir.trim() ? join(form.output_dir, filename) : '未设置成品目录',
    backup: form.backup_dir.trim() ? join(form.backup_dir, date.getFullYear() + '年',
      pad(date.getMonth() + 1) + '月', pad(date.getDate()) + '日',
      segment(sample?.partner, PARTNER_FALLBACK), segment(sample?.journal, JOURNAL_FALLBACK),
      filename) : '未设置备份目录',
  }
}
