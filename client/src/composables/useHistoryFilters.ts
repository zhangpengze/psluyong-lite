import { computed, ref, watch } from 'vue'
import type { HistoryRange } from '../api/sidecar'

export function useHistoryFilters(scope = '') {
  /** 关键词与下拉筛选也持久化：关掉记录窗重开不丢（模板/代理失效会自动清空，见下方 watch） */
  const FILTERS_KEY = 'psluyong-lite.history-filters' + scope
  function loadFilters(): { keyword: string; journal: string; tpl: string; partner: string; status: string } {
    try {
      const raw = JSON.parse(localStorage.getItem(FILTERS_KEY) || '{}') as Record<string, unknown>
      return {
        keyword: typeof raw.keyword === 'string' ? raw.keyword : '',
        journal: typeof raw.journal === 'string' ? raw.journal : '',
        tpl: typeof raw.tpl === 'string' ? raw.tpl : '',
        partner: typeof raw.partner === 'string' ? raw.partner : '',
        // 旧版本可能记住 failed；历史接口现在只返回已入库成功成果。
        status: '',
      }
    } catch {
      return { keyword: '', journal: '', tpl: '', partner: '', status: '' }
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
  const RANGE_KEY = 'psluyong-lite.history-range' + scope
  const DATES_KEY = 'psluyong-lite.history-dates' + scope
  const range = ref<QuickRange>('all')
  try {
    const saved = localStorage.getItem(RANGE_KEY)
    range.value = RANGES.find((r) => r.key === saved)?.key ?? 'all'
  } catch {
    /* 存储不可用时使用默认区间 */
  }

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
  const fTemplate = ref(initFilters.tpl)
  const fJournal = ref(initFilters.journal)
  const fPartner = ref(initFilters.partner)
  const fStatus = ref(initFilters.status)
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

  // 筛选条件持久化到 localStorage：关窗重开不丢
  watch([keyword, fJournal, fTemplate, fPartner, fStatus], () => {
    try {
      localStorage.setItem(
        FILTERS_KEY,
        JSON.stringify({
          keyword: keyword.value,
          journal: fJournal.value,
          tpl: fTemplate.value,
          partner: fPartner.value,
          status: fStatus.value,
        }),
      )
    } catch {
      /* 存储不可用仅本次会话记住 */
    }
  })
  return { keyword, fJournal, fTemplate, fPartner, fStatus, RANGES, range, custom, dStart, dEnd }
}
