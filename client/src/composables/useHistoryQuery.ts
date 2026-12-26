/**
 * 记录查询状态机（composable）
 *
 * 记录窗的一切「看哪些记录」都在这里：快捷区间 / 自定义起止日期（本地记忆）、
 * 关键词与下拉筛选、加载与回显区间、汇总行、按日期分组。
 * HistoryPanel 只负责把这套状态画出来。
 */

import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import {
  api,
  type HistoryItem,
} from '../api/sidecar'
import { groupByDate, localDateKey } from '../utils/history'
import { useHistoryFilters } from './useHistoryFilters'
import { useToast } from './useToast'

interface HistoryQueryOptions {
  scope?: string
  offline?: () => boolean
  /** 外部版本号（主窗生成成功 +1）：变了就重拉一次 */
  version: () => number
}

/** 本机队列里的一条记录（待上传 / 需处理），离线时记录窗照常能看到 */
export interface LocalQueueItem {
  dead: boolean
  title: string
  author: string
  reason: string
  date: string
  template?: string
  partner?: string
  buffered?: boolean
}

export function useHistoryQuery(opts: HistoryQueryOptions) {
  const { toast } = useToast()
  const items = ref<HistoryItem[]>([])
  const loading = ref(true)
  const refreshing = ref(false)
  const error = ref('')
  /** 未配置服务器（仅本机使用）：不是故障，展示本地队列 */
  const unconfigured = ref(false)
  const localItems = ref<LocalQueueItem[]>([])
  const localTotal = ref(0)

  async function loadLocalQueue() {
    try {
      const res = await api.queueDetails(1, 200)
      if (res.ok) {
        localItems.value = res.items
        localTotal.value = res.total ?? res.items.length
      }
    } catch { /* 本机服务异常时保留上一次读数 */ }
  }

  const { keyword, fJournal, fTemplate, fPartner, fStatus, RANGES, range, custom, dStart, dEnd } = useHistoryFilters(opts.scope)

  /** 服务端命中的总条数：可能大于本页拉回的条数（条数上限） */
  const total = ref(0)
  const exportLimit = ref<number | null>(null)
  const page = ref(1)
  const pages = ref(1)
  const PAGE_SIZE = 50
  const loadingMore = ref(false)
  const hasUpdates = ref(false)
  /** 服务端回显的"真正生效"区间：只填起始日时它会补上结束日，界面照它显示 */
  const spanStart = ref('')
  const spanEnd = ref('')

  const facets = ref<{ journals?: string[]; templates: string[]; partners: string[] }>()
  const journalOptions = computed(() => [...new Set([...(facets.value?.journals ?? []), fJournal.value].filter(Boolean))])
  const templateOptions = computed(() => [...new Set([...(facets.value?.templates ?? []), fTemplate.value].filter(Boolean))])
  const partnerOptions = computed(() => [...new Set([...(facets.value?.partners ?? []), fPartner.value].filter(Boolean))])
  const filters = computed(() => ({
    journal_name: fJournal.value, journal_time: fTemplate.value, partner: fPartner.value,
  }))

  /** 服务端业务日期：优先用它；拿不到（离线）才退回本机日期 */
  const serverToday = ref('')
  const todayStr = computed(() => serverToday.value || localDateKey(new Date()))

  const serverTodayCount = ref<number>()
  const todayCount = computed(() => serverTodayCount.value ??
    (items.value.length === total.value ? items.value.filter(it => it.work_date === todayStr.value).length : undefined))

  /** 当前区间是否包含今天：不含就别在标题后面挂「今日 0」，那会被读成"今天一条都没生成" */
  const includesToday = computed(
    () => !spanStart.value || !spanEnd.value || (spanStart.value <= todayStr.value && todayStr.value <= spanEnd.value),
  )

  const displayItems = items

  // 每个员工只保留最近一次查询的记录快照。图片仍按需通过原代理预览。
  // v2 清掉升级前可能含 failed 行的旧快照，统一到“已入库成果”口径。
  const cacheKey = 'psluyong-lite.history-snapshot.v2' + opts.scope
  const cachedAt = ref('')
  const queryKey = computed(() => JSON.stringify([custom.value ? 'custom' : range.value,
    dStart.value, dEnd.value, keyword.value.trim(), fStatus.value, fJournal.value, fTemplate.value, fPartner.value]))
  function saveSnapshot() {
    if (!opts.scope) return
    try {
      localStorage.setItem(cacheKey, JSON.stringify({
        key: queryKey.value, saved: new Date().toISOString(), rows: items.value.slice(0, 200).map(it => ({
          id: it.id, work_date: it.work_date, created_at: it.created_at, status: it.status,
          author: it.author, title: it.title, template_name: it.template_name,
          journal_name: it.journal_name, partner_name: it.partner_name,
          error_message: it.error_message, processing_ms: it.processing_ms,
          has_image: it.has_image, image_filename: it.image_filename,
        })),
        total: total.value, start: spanStart.value, end: spanEnd.value, facets: facets.value,
      }))
    } catch { /* 本地存储空间不足不影响在线查询 */ }
  }

  function restoreSnapshot() {
    if (!opts.scope || !opts.offline?.()) return false
    try {
      const snapshot = JSON.parse(localStorage.getItem(cacheKey) || 'null')
      if (snapshot?.key !== queryKey.value || !Array.isArray(snapshot.rows) ||
          !snapshot.rows.length || !Number.isInteger(snapshot.total) || !snapshot.saved ||
          !snapshot.rows.every((it: HistoryItem) => it && typeof it.created_at === 'string' && Number.isInteger(it.id))) return false
      items.value = snapshot.rows
      total.value = snapshot.total
      spanStart.value = snapshot.start
      spanEnd.value = snapshot.end
      facets.value = snapshot.facets
      cachedAt.value = snapshot.saved
      serverToday.value = localDateKey(new Date())
      serverTodayCount.value = undefined
      page.value = pages.value = 1
      return true
    } catch { return false }
  }

  /** 区间/日期连着改（手打日期每敲一段就变一次）时，只发最后一次请求 */
  const LOAD_DEBOUNCE_MS = 250
  let debounceTimer: number | undefined
  /** 请求序号：只采纳最后一次请求的响应，慢的旧响应不能盖掉新的 */
  let loadSeq = 0

  /** silent：手动刷新时保留当前列表，不闪骨架屏；append：加载下一页 */
  async function load(silent = false, append = false) {
    const nextPage = append ? page.value + 1 : 1
    // 被挡掉的调用不能占序号：否则正在飞的那次请求会被判成过期，loadingMore 再也回不去
    if (append && (loading.value || refreshing.value || loadingMore.value || nextPage > pages.value)) return
    const seq = ++loadSeq
    if (append) {
      loadingMore.value = true
    } else if (silent) {
      refreshing.value = true
    } else {
      loading.value = true
    }
    error.value = ''
    try {
      const res = await api.history(custom.value ? 'custom' : range.value,
        dStart.value, dEnd.value, nextPage, PAGE_SIZE, keyword.value.trim(), fStatus.value, filters.value)
      // 期间又发过新请求：这份响应已经过期，丢掉（否则慢的旧区间会盖掉新选的）
      if (seq !== loadSeq) return
      if (!res.ok) {
        if (res.server_unconfigured) {
          unconfigured.value = true
          items.value = []
          total.value = 0
          page.value = pages.value = 1
          spanStart.value = res.start || ''
          spanEnd.value = res.end || ''
          if (res.today) serverToday.value = res.today
          await loadLocalQueue()
          return
        }
        throw new Error(res.error || '加载失败')
      }
      unconfigured.value = false
      cachedAt.value = ''
      const incoming = res.items ?? []
      // 日期口径以服务端为准：员工机时钟/时区不对时，"今天"仍然对得上
      if (!append || (res.today && res.today !== serverToday.value) || res.total !== total.value) {
        serverTodayCount.value = res.today_count ?? undefined
      }
      if (res.today) serverToday.value = res.today
      if (append) {
        // 分页间有新记录插入时，上一页末尾可能再次出现在本页开头。
        const seen = new Set(items.value.map(it => it.id))
        items.value = [...items.value, ...incoming.filter(it => !seen.has(it.id))]
      } else {
        items.value = incoming
        facets.value = res.facets
        hasUpdates.value = false
      }
      exportLimit.value = res.export_limit ?? null
      total.value = res.total ?? items.value.length
      page.value = res.page ?? nextPage
      pages.value = res.pages ?? 1
      spanStart.value = res.start || ''
      spanEnd.value = res.end || ''
      saveSnapshot()
    } catch (e) {
      if (seq !== loadSeq) return
      const message = e instanceof Error ? e.message : '加载失败'
      if (append || (silent && items.value.length)) {
        toast(`${append ? '加载更多失败' : '刷新失败'}，已保留原记录：${message}`, 'warning')
      } else if (!restoreSnapshot()) {
        error.value = message
        // 离线且没有缓存：至少把本地待上传/需处理的记录亮出来，不让窗口只剩红条
        void loadLocalQueue()
      }
    } finally {
      // 过期请求不能把新一轮的 loading 清掉（那样骨架屏会提前消失、露出旧数据）
      if (seq === loadSeq) {
        loading.value = false
        refreshing.value = false
        loadingMore.value = false
      }
    }
  }

  /** 携带同一组筛选条件加载下一页。 */
  function loadMore() {
    if (page.value < pages.value) void load(false, true)
  }

  /** 导出当前区间（含自定义日期）到本机 CSV */
  const exporting = ref(false)
  const exportMsg = ref('')
  /** 上次导出落到的目录：提示行悬停可看全路径，也用于"打开所在文件夹" */
  const exportDir = ref('')
  let exportVersion = 0
  async function exportRecords(filtered = false) {
    if (exporting.value || cachedAt.value) return
    const version = exportVersion
    exporting.value = true
    exportMsg.value = ''
    exportDir.value = ''
    try {
      const res = await api.exportMyRecords(custom.value ? 'custom' : range.value, dStart.value, dEnd.value,
        filtered ? { ...filters.value, q: keyword.value.trim(), status: fStatus.value } : undefined)
      if (version !== exportVersion) return
      if (!res.ok) {
        exportMsg.value = res.error || '导出失败'
        return
      }
      exportMsg.value = res.truncated
        ? '已导出（服务端单次上限，较旧记录未包含）'
        : `已导出 ${res.path?.split(/[\\/]/).pop() || 'CSV'}`
      exportDir.value = res.dir || ''
      if (res.dir && !(await api.openFolder(res.dir).catch(() => null))?.ok && version === exportVersion) {
        exportMsg.value += '，未能自动打开文件夹'
      }
    } catch (e) {
      if (version === exportVersion) exportMsg.value = e instanceof Error ? e.message : '导出失败'
    } finally {
      exporting.value = false
    }
  }

  /** 手动刷新：保留当前列表，不闪骨架屏 */
  function reload() {
    // 错误页/空列表没有旧内容可保留，必须进入 loading，避免重试时先闪一下“没有记录”。
    void load(items.value.length > 0)
  }

  // 回调形式调用 load()：直接把 load 交给 watch 会把 (newVal, oldVal) 当 silent 传进去
  watch(() => opts.version(), () => {
    if (page.value > 1 || loadingMore.value) hasUpdates.value = true
    else if (!debounceTimer) reload()
  })
  watch([range, dStart, dEnd, keyword, fStatus, fJournal, fTemplate, fPartner], () => {
    ++loadSeq
    ++exportVersion
    exportMsg.value = ''
    exportDir.value = ''
    cachedAt.value = ''
    items.value = []
    hasUpdates.value = false
    total.value = 0
    serverTodayCount.value = undefined
    page.value = pages.value = 1
    loading.value = true
    // 防抖：日期框每敲一段就触发一次，不等人输完就发请求纯属浪费
    if (debounceTimer) window.clearTimeout(debounceTimer)
    debounceTimer = window.setTimeout(() => {
      debounceTimer = undefined
      void load()
    }, LOAD_DEBOUNCE_MS)
  })

  /** 点快捷档位 = 放弃自定义日期（否则 chip 显示"近 7 天"但实际查的是别的区间） */
  function pickQuick(key: typeof range.value) {
    dStart.value = ''
    dEnd.value = ''
    range.value = key
  }

  function clearDates() {
    dStart.value = ''
    dEnd.value = ''
  }

  /** 是否正只看这一天 */
  function isPickedDay(key: string): boolean {
    return dStart.value === key && dEnd.value === key
  }

  /** 点日期分组标题 = 只看这天；再点一次取消（比手打日期快得多） */
  function toggleDay(key: string) {
    if (isPickedDay(key)) {
      clearDates()
    } else {
      dStart.value = key
      dEnd.value = key
    }
  }

  /** 日期分组：今天 / 昨天 / 具体日期，组内保持服务端返回顺序 */
  const groups = computed(() => groupByDate(displayItems.value, new Date(`${todayStr.value}T12:00:00`)))

  let dayTimer: number | undefined
  onMounted(() => {
    // 首次挂载自己拉一次：watch 只在 version/range 变化时触发
    void load()
    let lastDay = localDateKey(new Date())
    dayTimer = window.setInterval(() => {
      const day = localDateKey(new Date())
      if (day === lastDay || loading.value || refreshing.value || loadingMore.value) return
      lastDay = day
      if (page.value > 1) hasUpdates.value = true
      else reload()
    }, 60_000)
  })

  onUnmounted(() => {
    ++loadSeq
    ++exportVersion
    window.clearInterval(dayTimer)
    if (debounceTimer) window.clearTimeout(debounceTimer)
  })

  return {
    RANGES,
    range,
    custom,
    dStart,
    dEnd,
    todayStr,
    todayCount,
    includesToday,
    cachedAt,
    unconfigured,
    localItems,
    localTotal,
    spanStart,
    spanEnd,
    keyword,
    refreshing,
    loading,
    error,
    items,
    displayItems,
    fTemplate,
    fJournal,
    fPartner,
    fStatus,
    templateOptions,
    journalOptions,
    partnerOptions,
    groups,
    total,
    page,
    pages,
    loadingMore,
    hasUpdates,
    loadMore,
    exporting,
    exportLimit,
    exportMsg,
    exportDir,
    exportRecords,
    pickQuick,
    clearDates,
    toggleDay,
    reload,
  }
}
