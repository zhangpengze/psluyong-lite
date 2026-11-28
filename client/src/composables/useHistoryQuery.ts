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
  type HistoryRange,
} from '../api/sidecar'
import { groupByDate, localDateKey } from '../utils/history'

interface HistoryQueryOptions {
  /** 外部版本号（主窗生成成功 +1）：变了就重拉一次 */
  version: () => number
  /** 列表变化后回传 { total, today } 给外壳（托盘气泡用） */
  onStats: (stats: { total: number; today: number }) => void
}

export function useHistoryQuery(opts: HistoryQueryOptions) {
  const items = ref<HistoryItem[]>([])
  const loading = ref(true)
  const refreshing = ref(false)
  const error = ref('')

  /** 关键词与下拉筛选也持久化：关掉记录窗重开不丢（模板/伙伴失效会自动清空，见下方 watch） */
  const FILTERS_KEY = 'psluyong-lite.history-filters'
  function loadFilters(): { keyword: string; tpl: string; partner: string; status: string } {
    try {
      const raw = JSON.parse(localStorage.getItem(FILTERS_KEY) || '{}') as Record<string, unknown>
      return {
        keyword: typeof raw.keyword === 'string' ? raw.keyword : '',
        tpl: typeof raw.tpl === 'string' ? raw.tpl : '',
        partner: typeof raw.partner === 'string' ? raw.partner : '',
        status: typeof raw.status === 'string' ? raw.status : '',
      }
    } catch {
      return { keyword: '', tpl: '', partner: '', status: '' }
    }
  }
  const initFilters = loadFilters()
  const keyword = ref(initFilters.keyword)

  /** 快捷区间档位（不含 custom：只要员工动了日期框，就自动变成自定义区间） */
  type QuickRange = Exclude<HistoryRange, 'custom'>
  const RANGES: { key: QuickRange; label: string }[] = [
    { key: 'today', label: '今天' },
    { key: '7', label: '近 7 天' },
    { key: '30', label: '近 30 天' },
    { key: 'all', label: '全部' },
  ]
  const RANGE_KEY = 'psluyong-lite.history-range'
  const DATES_KEY = 'psluyong-lite.history-dates'
  const range = ref<QuickRange>((localStorage.getItem(RANGE_KEY) as QuickRange) || 'all')

  /** 自定义起止日期（YYYY-MM-DD，与 <input type="date"> 的 value 一致） */
  function loadDates(): [string, string] {
    try {
      const raw = JSON.parse(localStorage.getItem(DATES_KEY) || '{}') as { start?: string; end?: string }
      return [raw.start || '', raw.end || '']
    } catch {
      return ['', '']
    }
  }
  const [initStart, initEnd] = loadDates()
  const dStart = ref(initStart)
  const dEnd = ref(initEnd)
  /** 任一头有日期 = 自定义区间（快捷档位让位，chip 全部变灰） */
  const custom = computed(() => !!(dStart.value || dEnd.value))

  /** 服务端命中的总条数：可能大于本页拉回的条数（条数上限） */
  const total = ref(0)
  const page = ref(1)
  const pages = ref(1)
  const PAGE_SIZE = 50
  const loadingMore = ref(false)
  /** 服务端回显的"真正生效"区间：只填起始日时它会补上结束日，界面照它显示 */
  const spanStart = ref('')
  const spanEnd = ref('')

  // 筛选：模板 / 合作伙伴 / 状态（在已拉回的条目里过滤，选项从数据里长出来）
  const fTemplate = ref(initFilters.tpl)
  const fPartner = ref(initFilters.partner)
  const fStatus = ref(initFilters.status)
  const templateOptions = computed(() => [...new Set(items.value.map((it) => it.template_name).filter(Boolean))])
  const partnerOptions = computed(() => [...new Set(items.value.map((it) => it.partner_name).filter(Boolean))])

  /** 服务端业务日期：优先用它；拿不到（离线）才退回本机日期 */
  const serverToday = ref('')
  const todayStr = computed(() => serverToday.value || localDateKey(new Date()))

  const todayCount = computed(() => items.value.filter((it) => it.work_date === todayStr.value).length)

  /** 当前区间是否包含今天：不含就别在标题后面挂「今日 0」，那会被读成"今天一条都没生成" */
  const includesToday = computed(
    () => !spanStart.value || !spanEnd.value || (spanStart.value <= todayStr.value && todayStr.value <= spanEnd.value),
  )

  const displayItems = computed(() => {
    const kw = keyword.value.trim().toLowerCase()
    return items.value.filter(
      (it) =>
        (!kw ||
          it.author.toLowerCase().includes(kw) ||
          it.title.toLowerCase().includes(kw) ||
          it.template_name.toLowerCase().includes(kw) ||
          (it.partner_name || '').toLowerCase().includes(kw)) &&
        (!fTemplate.value || it.template_name === fTemplate.value) &&
        (!fPartner.value || it.partner_name === fPartner.value) &&
        (!fStatus.value || it.status === fStatus.value),
    )
  })

  /** 区间/日期连着改（手打日期每敲一段就变一次）时，只发最后一次请求 */
  const LOAD_DEBOUNCE_MS = 250
  let debounceTimer: number | undefined
  /** 请求序号：只采纳最后一次请求的响应，慢的旧响应不能盖掉新的 */
  let loadSeq = 0

  /** silent：手动刷新时保留当前列表，不闪骨架屏；append：加载下一页 */
  async function load(silent = false, append = false) {
    const nextPage = append ? page.value + 1 : 1
    // 被挡掉的调用不能占序号：否则正在飞的那次请求会被判成过期，loadingMore 再也回不去
    if (append && (loadingMore.value || nextPage > pages.value)) return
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
      const res = custom.value
        ? await api.history('custom', dStart.value, dEnd.value, nextPage, PAGE_SIZE)
        : await api.history(range.value, '', '', nextPage, PAGE_SIZE)
      // 期间又发过新请求：这份响应已经过期，丢掉（否则慢的旧区间会盖掉新选的）
      if (seq !== loadSeq) return
      const incoming = res.items ?? []
      // 日期口径以服务端为准：员工机时钟/时区不对时，"今天"仍然对得上
      if (res.today) serverToday.value = res.today
      items.value = append ? [...items.value, ...incoming] : incoming
      total.value = res.total ?? items.value.length
      page.value = res.page ?? nextPage
      pages.value = res.pages ?? 1
      spanStart.value = res.start || ''
      spanEnd.value = res.end || ''
      if (!res.ok) error.value = res.error || '加载失败'
    } catch (e) {
      if (seq !== loadSeq) return
      error.value = e instanceof Error ? e.message : '加载失败'
    } finally {
      // 过期请求不能把新一轮的 loading 清掉（那样骨架屏会提前消失、露出旧数据）
      if (seq === loadSeq) {
        loading.value = false
        refreshing.value = false
        loadingMore.value = false
      }
    }
  }

  /** 加载下一页；筛选条件不变，只在已加载的数据上做本地筛选 */
  function loadMore() {
    if (page.value < pages.value) void load(false, true)
  }

  /** 导出当前区间（含自定义日期）到本机 CSV */
  const exporting = ref(false)
  const exportMsg = ref('')
  /** 上次导出落到的目录：提示行悬停可看全路径，也用于"打开所在文件夹" */
  const exportDir = ref('')
  async function exportRecords() {
    if (exporting.value) return
    exporting.value = true
    exportMsg.value = ''
    exportDir.value = ''
    try {
      const res = custom.value
        ? await api.exportMyRecords('custom', dStart.value, dEnd.value)
        : await api.exportMyRecords(range.value)
      if (!res.ok) {
        exportMsg.value = res.error || '导出失败'
        return
      }
      exportMsg.value = res.truncated
        ? '已导出（服务端单次上限，较旧记录未包含）'
        : `已导出 ${res.path?.split(/[\\/]/).pop() || 'CSV'}`
      exportDir.value = res.dir || ''
      if (res.dir) void api.openFolder(res.dir)
    } catch (e) {
      exportMsg.value = e instanceof Error ? e.message : '导出失败'
    } finally {
      exporting.value = false
    }
  }

  /** 手动刷新：保留当前列表，不闪骨架屏 */
  function reload() {
    void load(true)
  }

  // 回调形式调用 load()：直接把 load 交给 watch 会把 (newVal, oldVal) 当 silent 传进去
  watch([() => opts.version(), range, dStart, dEnd], () => {
    // 防抖：日期框每敲一段就触发一次，不等人输完就发请求纯属浪费
    if (debounceTimer) window.clearTimeout(debounceTimer)
    debounceTimer = window.setTimeout(() => {
      debounceTimer = undefined
      void load()
    }, LOAD_DEBOUNCE_MS)
  })
  watch(range, (r) => {
    try {
      localStorage.setItem(RANGE_KEY, r)
    } catch {
      /* 存储不可用仅本次会话记住 */
    }
  })
  watch([dStart, dEnd], ([s, e]) => {
    try {
      localStorage.setItem(DATES_KEY, JSON.stringify({ start: s, end: e }))
    } catch {
      /* 同上 */
    }
  })
  watch([items, todayCount], () => opts.onStats({ total: items.value.length, today: todayCount.value }))

  // 筛选条件持久化到 localStorage：关窗重开不丢
  watch([keyword, fTemplate, fPartner, fStatus], () => {
    try {
      localStorage.setItem(
        FILTERS_KEY,
        JSON.stringify({
          keyword: keyword.value,
          tpl: fTemplate.value,
          partner: fPartner.value,
          status: fStatus.value,
        }),
      )
    } catch {
      /* 存储不可用仅本次会话记住 */
    }
  })
  // 模板/伙伴选项是从数据里长出来的：持久化的值若已不在列表里（被删/改名），自动清空以免把列表筛空
  watch(templateOptions, (opts) => {
    if (fTemplate.value && !opts.includes(fTemplate.value)) fTemplate.value = ''
  })
  watch(partnerOptions, (opts) => {
    if (fPartner.value && !opts.includes(fPartner.value)) fPartner.value = ''
  })

  /** 点快捷档位 = 放弃自定义日期（否则 chip 显示"近 7 天"但实际查的是别的区间） */
  function pickQuick(key: QuickRange) {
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

  function clearAllFilters() {
    keyword.value = ''
    fTemplate.value = ''
    fPartner.value = ''
    fStatus.value = ''
    clearDates()
  }

  /** 筛选行右侧那行小字：区间 + 总数 + 今日，被关键词/下拉筛掉时再补一句"显示 N 条" */
  const summary = computed(() => {
    const parts: string[] = []
    // 自定义区间才回显生效跨度：只填起始日时服务端会补一个结束日，不显示就对不上
    if (custom.value && spanStart.value && spanEnd.value) {
      parts.push(spanStart.value === spanEnd.value ? spanStart.value : `${spanStart.value} ~ ${spanEnd.value}`)
    }
    parts.push(`共 ${total.value} 条`)
    if (includesToday.value) parts.push(`今日 ${todayCount.value}`)
    if (displayItems.value.length !== items.value.length) parts.push(`显示 ${displayItems.value.length} 条`)
    else if (items.value.length < total.value) parts.push(`已加载 ${items.value.length}/${total.value} 条`)
    return parts.join(' · ')
  })

  /** 日期分组：今天 / 昨天 / 具体日期，组内保持服务端返回顺序 */
  const groups = computed(() => groupByDate(displayItems.value))

  onMounted(() => {
    // 首次挂载自己拉一次：watch 只在 version/range 变化时触发
    void load()
  })

  onUnmounted(() => {
    if (debounceTimer) window.clearTimeout(debounceTimer)
  })

  return {
    RANGES,
    range,
    custom,
    dStart,
    dEnd,
    todayStr,
    keyword,
    refreshing,
    loading,
    error,
    items,
    displayItems,
    fTemplate,
    fPartner,
    fStatus,
    templateOptions,
    partnerOptions,
    summary,
    groups,
    page,
    pages,
    loadingMore,
    loadMore,
    exporting,
    exportMsg,
    exportDir,
    exportRecords,
    pickQuick,
    clearDates,
    toggleDay,
    clearAllFilters,
    reload,
  }
}
