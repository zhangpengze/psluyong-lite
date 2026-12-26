/**
 * sidecar 通信层
 *
 * sidecar 只绑 127.0.0.1:8765，前端所有动作都走这里，
 * 好处是错误提示能统一成员工看得懂的中文。
 *
 * 类型定义在 ./types（这个文件只放"怎么调"，不放"长什么样"），
 * 这里再导出一次，调用方继续 `from '../api/sidecar'` 就行。
 */

import type {
  ClientConfig,
  ConnectionTestResult,
  ExportResult,
  ExportStatusRunning,
  HistoryItem,
  HistoryRange,
  PsInfo,
  TemplateItem,
} from './types'

export type {
  ClientConfig,
  ConnectionTestResult,
  ExportFail,
  ExportOk,
  ExportResult,
  ExportStatusRunning,
  HistoryItem,
  HistoryRange,
  PsInfo,
  TemplateItem,
} from './types'

const BASE = 'http://127.0.0.1:8765'

interface HistoryFilters {
  journal_name?: string
  template_name?: string
  journal_time?: string
  partner?: string
  q?: string
  status?: string
}

interface QueueResult {
  ok: boolean
  sent: number
  skipped: number
  lost: number
  remaining: number
  dead: number
  blocked?: number
  block_reason?: string
  restored?: number
  failed?: number
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let resp: Response
  try {
    resp = await fetch(`${BASE}${path}`, {
      // /status、/config、/history 都会随配置与补传变化；WebView2 可能对无缓存头的
      // GET 使用启发式缓存，导致保存后主窗仍拿到旧配置。所有 JSON 请求统一绕过缓存。
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      ...init,
    })
  } catch {
    if (init?.signal?.aborted) throw new Error(path === '/export'
      ? '提交超时，任务可能已启动。请先检查成品保存目录，避免重复生成。'
      : '本地服务响应超时，请稍后重试')
    // sidecar 崩溃后会由 Tauri 自动拉起（几秒内），不必让员工手动重启软件
    throw new Error('本地服务正在重启，请稍后重试')
  }

  const text = await resp.text()
  let data: any = {}
  try {
    data = text ? JSON.parse(text) : {}
  } catch {
    throw new Error(`本地服务返回异常（HTTP ${resp.status}）`)
  }
  return data as T
}

export const api = {
  status: () =>
    request<{
      ok: boolean
      server_reachable: boolean
      /** 是否已配置服务器（空地址/出厂本机调试值 = 未配置，仅本机使用） */
      server_configured?: boolean
      com_available: boolean
      com_error?: string
      platform: string
      ps: PsInfo
      config: ClientConfig
      pending: number
      dead: number
      /** 跑完但还没结算（既没进服务器也没进队列）的次数，正常恒为 0 */
      origins?: { source: string; count: number }[]
      unsynced?: number
      /** 其中因环境/配置受阻（401/403/404）的条数——修好 Key 或地址后自动补传 */
      pending_blocked?: number
      /** 受阻原因（服务端原文），界面上直接给员工看 */
      blocked_reason?: string
      busy: boolean
      machine: string
      version: string
      log_dir: string
      /** 配置被自愈过（损坏→从备份恢复 / 重置默认值）的说明，空串=没事 */
      config_recovered?: string
    }>('/status', { signal: AbortSignal.timeout(12_000) }),

  /** 重新识别本机 Photoshop（装完/换版本后点一下） */
  detectPs: () => request<{ ok: boolean; ps: PsInfo }>('/ps/detect', {
    method: 'POST',
    signal: AbortSignal.timeout(45_000),
  }),
  checkEnvironment: (options?: {
    scope: 'local' | 'directories'
    paths: Pick<ClientConfig, 'ps_path' | 'output_dir' | 'backup_enabled' | 'backup_dir'>
  }) => request<{
    ok: boolean; error?: string; checks: { name: string; ok: boolean; message: string }[]
  }>('/environment', { method: 'POST', body: JSON.stringify(options), signal: AbortSignal.timeout(100_000) }),

  getConfig: () => request<{ ok: boolean; config: ClientConfig }>('/config', { signal: AbortSignal.timeout(10_000) }),
  addPartner: (name: string) =>
    request<{ ok: true; partners: string[] } | { ok: false; error: string }>('/config/partners', {
      method: 'POST', body: JSON.stringify({ name }), signal: AbortSignal.timeout(10_000),
    }),

  /**
   * 用表单里此刻填的地址与 Key 测一次连接（不读磁盘、不保存）。
   * level 区分了"地址不通"和"Key 不对"，界面必须如实转述。
   */
  testConfig: (serverUrl: string, apiKey: string) =>
    request<{ ok: boolean; result: ConnectionTestResult }>('/config/test', {
      method: 'POST',
      body: JSON.stringify({ server_url: serverUrl, api_key: apiKey }),
      signal: AbortSignal.timeout(30_000),
    }),

  saveConfig: (patch: Partial<ClientConfig>) =>
    request<{ ok: boolean; config: ClientConfig; error?: string }>('/config', {
      method: 'POST',
      body: JSON.stringify(patch),
      signal: AbortSignal.timeout(15_000),
    }),

  templateThumbnail: (id: string) => `${BASE}/templates/thumbnail?id=${encodeURIComponent(id)}`,
  templates: () =>
    request<{
      ok: boolean
      items: TemplateItem[]
      template_dir: string
      warning?: string
      error?: string
    }>('/templates', { signal: AbortSignal.timeout(15_000) }),

  visibleTemplates: () =>
    request<{ ok: boolean; items: TemplateItem[]; template_dir?: string; warning?: string; error?: string }>(
      '/templates/visible', { signal: AbortSignal.timeout(15_000) },
    ),

  /** 上传 PSD：multipart 不能走 request()，那里写死了 JSON 头 */
  uploadTemplates: async (files: File[]) => {
    const form = new FormData()
    files.forEach((f) => form.append('files', f, f.name))

    let resp: Response
    const signal = AbortSignal.timeout(120_000)
    try {
      resp = await fetch(`${BASE}/templates/upload`, { method: 'POST', body: form, signal })
    } catch {
      throw new Error(signal.aborted ? '导入模板超时，请稍后重试' : '本地服务正在重启，请稍后重试')
    }
    const text = await resp.text()
    try {
      const payload = JSON.parse(text) as {
        ok?: boolean
        saved?: unknown
        errors?: unknown
        error?: unknown
        items?: unknown
      }
      const errors = Array.isArray(payload.errors)
        ? payload.errors.map(String)
        : typeof payload.error === 'string' && payload.error ? [payload.error] : []
      return {
        ok: payload.ok === true,
        saved: Array.isArray(payload.saved) ? payload.saved.map(String) : [],
        errors,
        items: Array.isArray(payload.items) ? payload.items as TemplateItem[] : [],
      }
    } catch {
      throw new Error(`导入模板失败（HTTP ${resp.status}）`)
    }
  },

  saveTemplateSettings: (filename: string, journal: string, show: boolean) =>
    request<{ ok: boolean; items?: TemplateItem[]; error?: string }>('/templates/settings', {
      method: 'POST',
      body: JSON.stringify({ filename, journal, show }),
      signal: AbortSignal.timeout(15_000),
    }),

  journalPreset: (action: 'add' | 'rename' | 'remove', name = '', old = '') =>
    request<{ ok: boolean; presets?: string[]; items?: TemplateItem[]; error?: string }>(
      '/templates/journals/preset',
      {
        method: 'POST',
        body: JSON.stringify({ action, name, old }),
        signal: AbortSignal.timeout(15_000),
      },
    ),

  deleteTemplate: (name: string) =>
    request<{ ok: boolean; items?: TemplateItem[]; error?: string }>('/templates/delete', {
      method: 'POST',
      body: JSON.stringify({ name }),
      signal: AbortSignal.timeout(15_000),
    }),

  openTemplateDir: () =>
    request<{ ok: boolean; path?: string; error?: string }>('/templates/open-dir', {
      method: 'POST',
      signal: AbortSignal.timeout(10_000),
    }),

  dicts: () => request<{ ok: boolean; grouped: Record<string, string[]> }>('/dicts', {
    signal: AbortSignal.timeout(10_000),
  }),

  exportImage: (payload: {
    employee_name?: string
    server_url?: string
    output_dir?: string
    template_id: string
    author: string
    title: string
    partner_name: string
    journal_name?: string
  }) =>
    request<{ ok: true; task_id: string; state: 'started' } | { ok: false; error: string; busy?: boolean }>(
      '/export',
      { method: 'POST', body: JSON.stringify(payload), signal: AbortSignal.timeout(20_000) },
    ),

  exportStatus: (taskId: string) =>
    request<ExportStatusRunning | ExportResult & { finished: true; task_id: string }>(
      `/export/status?task_id=${encodeURIComponent(taskId)}&local=1`, { signal: AbortSignal.timeout(30_000) },
    ),

  useImage: (taskId: string, action: 'open' | 'copy') =>
    request<{ ok: boolean; error?: string }>('/export/image', {
      method: 'POST', body: JSON.stringify({ task_id: taskId, action }), signal: AbortSignal.timeout(20_000),
    }),

  /** 取消生成：PS 挂住时员工唯一的自救手段 */
  cancelExport: (taskId: string) =>
    request<{ ok: boolean; task_id?: string; error?: string; message?: string }>('/export/cancel', {
      method: 'POST',
      body: JSON.stringify({ task_id: taskId }),
      signal: AbortSignal.timeout(10_000),
    }),

  /**
   * 记录列表。range 是快捷档（today/7/30/all），custom 由 start/end 决定
   * （YYYY-MM-DD，两头可以只给一头，sidecar 会补齐并回显真正生效的 start/end）。
   */
  history: (range: HistoryRange = '7', start = '', end = '', page = 1, size = 50, keyword = '', status = '', filters?: HistoryFilters) =>
    request<{
      ok: boolean
      items: HistoryItem[]
      export_limit?: number | null
      facets?: { journals?: string[]; templates: string[]; partners: string[] }
      total: number
      page: number
      pages: number
      range: string
      /** 回显：真正生效的起止日期，界面直接显示，避免"只填起始日"时歧义 */
      start: string
      end: string
      size: number
      /** 服务端业务日期（YYYY-MM-DD）：前端的"今天"以它为准 */
      today?: string
      today_count?: number | null
      error?: string
      /** 未配置服务器：不是故障，前端应展示本地队列而非报错 */
      server_unconfigured?: boolean
    }>(
      `/history?range=${range}&page=${page}&size=${size}` +
        (filters ? `&facets=1&${new URLSearchParams({ ...filters })}` : '') +
        (keyword ? `&q=${encodeURIComponent(keyword)}` : '') +
        (status ? `&status=${encodeURIComponent(status)}` : '') +
        (start ? `&start=${encodeURIComponent(start)}` : '') +
        (end ? `&end=${encodeURIComponent(end)}` : ''),
      { signal: AbortSignal.timeout(30_000) },
    ),

  /** 导出员工自己的记录到本机 exports 目录（CSV） */
  exportMyRecords: (range: HistoryRange = 'all', start = '', end = '', filters?: HistoryFilters) =>
    request<{
      ok: boolean
      path?: string
      dir?: string
      error?: string
      truncated?: boolean
      total?: string
    }>(
      `/history/export?range=${range}` +
        (filters ? `&${new URLSearchParams({ ...filters })}` : '') +
        (start ? `&start=${encodeURIComponent(start)}` : '') +
        (end ? `&end=${encodeURIComponent(end)}` : ''),
      { signal: AbortSignal.timeout(90_000) },
    ),

  /** version 传 created_at 之类的稳定值：图片是可变资源，没版本号浏览器会一直重拉 */
  imageUrl: (recordId: number, full = false, version: string | number = '') =>
    `${BASE}/history/${recordId}/image${full ? '?full=1' : ''}${
      version ? `${full ? '&' : '?'}v=${encodeURIComponent(String(version))}` : ''
    }`,

  openFolder: (path: string) =>
    request<{ ok: boolean; error?: string }>(`/open-folder?path=${encodeURIComponent(path)}`, {
      method: 'POST',
      signal: AbortSignal.timeout(10_000),
    }),

  /**
   * 一键诊断包：sidecar 生成 zip 存到本机固定目录并打开。
   * 不用 <a download>，因为 Tauri 窗口在部分 Windows 版本上点了没反应。
   */
  saveDiagnostics: () =>
    request<{ ok: boolean; path?: string; dir?: string; error?: string }>('/diagnostics/save', {
      method: 'POST',
      signal: AbortSignal.timeout(60_000),
    }),

  openLogs: () =>
    request<{ ok: boolean; path?: string; error?: string }>('/logs/open', {
      method: 'POST',
      signal: AbortSignal.timeout(10_000),
    }),

  flushQueue: () => request<QueueResult>('/queue/flush', {
    method: 'POST',
    signal: AbortSignal.timeout(120_000),
  }),

  reassignQueue: (source: string, count: number, employee: string, target: string) =>
    request<{ ok: boolean; moved: number; error?: string }>('/queue/reassign', {
      method: 'POST', body: JSON.stringify({ source, count, employee, target, confirmed: true }),
      signal: AbortSignal.timeout(15_000),
    }),

  queueDetails: (page: number, size = 10) => request<{
    ok: boolean
    items: { dead: boolean; title: string; author: string; reason: string; date: string; template?: string; partner?: string; buffered?: boolean }[]
    pages: number
    total?: number
  }>(`/queue/details?page=${page}&size=${size}`, { signal: AbortSignal.timeout(10_000) }),

  retryDead: () =>
    request<QueueResult>('/queue/retry-dead', {
      method: 'POST',
      signal: AbortSignal.timeout(120_000),
    }),
}
