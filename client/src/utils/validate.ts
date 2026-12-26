/**
 * 设置表单的字段校验（父面板保存前拦截 + 各分组内联提示共用一份规则，
 * 避免两处各写一版、改了一处忘另一处）
 */

/** 服务器地址必须以 http:// 或 https:// 开头（与 sidecar conn_test 的判定保持一致，
 * 否则 "httpblah" 这类串能过前端保存校验） */
const HTTP_URL_PREFIX = /^https?:\/\/\S+$/i

export function isHttpUrl(v: string): boolean {
  const raw = v.trim()
  // URL 构造器会把 http:/x 自动纠正成 http://x，因此先保留协议双斜杠检查
  if (!HTTP_URL_PREFIX.test(raw)) return false
  try {
    const url = new URL(raw)
    return (url.protocol === 'http:' || url.protocol === 'https:') && !!url.hostname
  } catch {
    return false
  }
}

/**
 * 首次配置是否真的填过服务器地址。
 *
 * sidecar 的默认值是 `http://127.0.0.1:8080`（本机调试用），对员工来说等于
 * 没配：记录只会发到自己电脑上，永远到不了 NAS。所以 loopback 一律视为未完成，
 * 否则首次启动的"还差几步"会直接显示已完成，员工点生成才发现传不上去。
 */
export function isServerUrlConfigured(v: string | null | undefined): boolean {
  const raw = (v ?? '').trim()
  if (!raw || !isHttpUrl(raw)) return false
  try {
    const url = new URL(raw)
    const host = url.hostname.toLowerCase().replace(/\.$/, '')
    // 仅在本机验收构建中允许明确指定的回环服务，普通发行包仍要求配置服务器。
    if (host === '127.0.0.1' && url.port && !url.username && !url.password &&
        url.href === import.meta.env.VITE_LOCAL_ACCEPTANCE_ORIGIN + '/') return true
    return !host.startsWith('127.') && !['localhost', '0.0.0.0', '[::]', '[::1]'].includes(host)
  } catch {
    return false
  }
}

/**
 * 路径字段必须是完整路径（Windows 盘符开头）。
 * 不拦的代价：员工填个「姓名」当时看不出问题，生成时 PS 才报
 * 「文件不存在」，谁都想不到是这里填错了（真实踩坑）。
 * 留空视为「用默认/自动识别」，允许通过；具体字段各自的默认语义由调用方提示。
 */
const WIN_ABS = /^[A-Za-z]:[\\/]/

export function isWinAbsPath(v: string): boolean {
  return !v.trim() || WIN_ABS.test(v.trim())
}

export function validOutput(value: string) {
  return !!value.trim() && isWinAbsPath(value)
}

export function validBackup(form: { backup_enabled: boolean; backup_dir: string; output_dir: string }) {
  const normalize = (value: string) => value.trim().replace(/[\\/]+/g, '\\').replace(/\\$/, '').toLowerCase()
  return !form.backup_enabled || (validOutput(form.backup_dir) && normalize(form.backup_dir) !== normalize(form.output_dir))
}
