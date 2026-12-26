/**
 * 记录查询：区间/日期连着改时的两个保证。
 *
 * 1. 防抖：日期框每敲一段就触发一次 watch，不等人输完就发请求。
 * 2. 只采纳最后一次响应：慢的旧区间后到，会把刚选好的新区间盖掉，
 *    界面显示的是 A 区间的数据、chip 却停在 B。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { nextTick, ref } from 'vue'
import { mount } from '@vue/test-utils'

const mocks = vi.hoisted(() => ({
  history: vi.fn(),
  queueDetails: vi.fn(),
}))

vi.mock('../api/sidecar', () => ({
  api: {
    history: (...args: unknown[]) => mocks.history(...args),
    queueDetails: (...args: unknown[]) => mocks.queueDetails(...args),
  },
}))

import { useHistoryQuery } from './useHistoryQuery'

function page(name: string) {
  return {
    ok: true,
    items: [{ id: 1, author: name, title: '', template_name: '', partner_name: '', work_date: '2026-11-20' }],
    total: 1,
    page: 1,
    pages: 1,
    range: 'all',
    start: '',
    end: '',
    size: 50,
  }
}

function mountQuery() {
  const version = ref(0)
  let query: ReturnType<typeof useHistoryQuery> | undefined
  const Host = {
    setup() {
      query = useHistoryQuery({ version: () => version.value })
      return () => null
    },
  }
  mount(Host as never)
  if (!query) throw new Error('composable 没有被调用')
  return { query, version }
}

async function settle() {
  for (let i = 0; i < 5; i++) await Promise.resolve()
}

describe('useHistoryQuery · 防抖与响应乱序', () => {
  beforeEach(() => {
    localStorage.clear()
    mocks.history.mockReset()
    mocks.history.mockResolvedValue(page('初始'))
    mocks.queueDetails.mockReset()
    mocks.queueDetails.mockResolvedValue({ ok: true, items: [], total: 0, pages: 1 })
    vi.useFakeTimers()
  })
  it('按业务日分组，筛选候选来自整个区间，匹配计数不受分页影响', async () => {
    const first = page('李四')
    mocks.history.mockResolvedValueOnce({
      ...first, today: '2026-11-20', today_count: 45, pages: 2, total: 51,
      facets: { templates: ['A', 'B'], partners: ['甲', '乙'] },
      items: [{ ...first.items[0], template_name: 'B', created_at: '2026-11-22T12:00:00Z' }],
    })
    localStorage.setItem('psluyong-lite.history-filters', JSON.stringify({ tpl: 'B' }))
    const { query } = mountQuery()
    await settle()
    expect(query.fTemplate.value).toBe('B')
    // 摘要卡片与底部计数直接读这几个值：总数取服务端命中数，不能退化成本页条数。
    expect(query.total.value).toBe(51)
    expect(query.items.value).toHaveLength(1)
    expect(query.pages.value).toBe(2)
    expect(query.todayCount.value).toBe(45)
    expect(query.includesToday.value).toBe(true)
    expect(query.templateOptions.value).toEqual(['A', 'B'])
    expect(query.partnerOptions.value).toEqual(['甲', '乙'])
    expect(mocks.history.mock.calls[0][7].journal_time).toBe('B')
    expect(query.groups.value[0].key).toBe('2026-11-20')
    expect(query.groups.value[0].label).toContain('今天')
  })
  afterEach(() => {
    vi.useRealTimers()
  })

  it('关键词和状态在服务端分页之前筛选，翻页后收到新记录不会跳回第一页', async () => {
    const { query, version } = mountQuery()
    await settle()
    query.keyword.value = ' 跨页 '
    query.fStatus.value = 'success'
    mocks.history.mockResolvedValueOnce({ ...page('跨页'), pages: 2, total: 2 })
    await vi.advanceTimersByTimeAsync(300)
    expect(mocks.history).toHaveBeenLastCalledWith('all', '', '', 1, 50, '跨页', 'success', {
      journal_name: '', journal_time: '', partner: '',
    })
    mocks.history.mockResolvedValueOnce({ ...page('跨页'), pages: 2, page: 2, total: 2 })
    query.loadMore()
    await settle()
    expect(mocks.history).toHaveBeenLastCalledWith('all', '', '', 2, 50, '跨页', 'success', {
      journal_name: '', journal_time: '', partner: '',
    })
    version.value++
    await nextTick()
    expect(query.hasUpdates.value).toBe(true)
    expect(query.page.value).toBe(2)
  })

  it('所属期刊和期刊时间分别作为筛选条件传给服务端', async () => {
    const { query } = mountQuery()
    await settle()
    query.fJournal.value = '教育研究'
    query.fTemplate.value = '教育研究2026年第5期'
    await vi.advanceTimersByTimeAsync(300)
    expect(mocks.history).toHaveBeenLastCalledWith('all', '', '', 1, 50, '', '', {
      journal_name: '教育研究', journal_time: '教育研究2026年第5期', partner: '',
    })
  })

  it('翻页断线保留原列表，重试按记录 ID 去重', async () => {
    mocks.history.mockResolvedValueOnce({ ...page('第一条'), total: 2, pages: 2 })
    const { query } = mountQuery()
    await settle()
    mocks.history.mockRejectedValueOnce(new Error('断线'))
    query.loadMore()
    await settle()
    expect(query.error.value).toBe('')
    expect(query.items.value).toHaveLength(1)
    expect(query.page.value).toBe(1)
    mocks.history.mockResolvedValueOnce({ ...page('第一条'), total: 2, pages: 2, page: 2,
      items: [...page('第一条').items, { ...page('第二条').items[0], id: 2 }] })
    query.loadMore()
    await settle()
    expect(query.items.value.map(it => it.id)).toEqual([1, 2])
  })

  it('换区间后不能显示旧数据和导出路径，筛选保留到新数据到达', async () => {
    const first = page('初始')
    first.items[0].template_name = 'A'
    mocks.history.mockResolvedValue(first)
    const { query } = mountQuery()
    await settle()
    query.fTemplate.value = 'A'
    query.exportDir.value = '旧目录'
    query.range.value = '7'
    await nextTick()
    expect(query.items.value).toEqual([])
    expect(query.exportDir.value).toBe('')
    expect(query.fTemplate.value).toBe('A')
    await vi.advanceTimersByTimeAsync(300)
    expect(query.fTemplate.value).toBe('A')
  })

  it('区间连着改三次只发一次请求（等人改完再拉）', async () => {
    const { query } = mountQuery()
    expect(mocks.history).toHaveBeenCalledTimes(1) // 首次挂载那一次

    query.range.value = '7'
    query.range.value = '30'
    query.range.value = 'today'
    await nextTick()
    await vi.advanceTimersByTimeAsync(100)
    expect(mocks.history).toHaveBeenCalledTimes(1)

    await vi.advanceTimersByTimeAsync(300)
    expect(mocks.history).toHaveBeenCalledTimes(2)
    expect(mocks.history.mock.calls[1][0]).toBe('today')
  })

  it('旧的慢响应后到：不覆盖新区间，也不提前清掉新一轮的 loading', async () => {
    let releaseOld: (v: unknown) => void = () => {}
    let releaseNew: (v: unknown) => void = () => {}
    mocks.history.mockImplementationOnce(() => new Promise((r) => (releaseOld = r)))
    mocks.history.mockImplementationOnce(() => new Promise((r) => (releaseNew = r)))

    const { query } = mountQuery()
    query.range.value = '7'
    await nextTick()
    await vi.advanceTimersByTimeAsync(300)
    expect(mocks.history).toHaveBeenCalledTimes(2)
    expect(query.loading.value).toBe(true)

    // 旧的那次（初始区间）这时才回来
    releaseOld(page('旧区间'))
    await settle()
    expect(query.items.value).toEqual([]) // 旧区间那份被丢掉，列表还是空的
    expect(query.loading.value).toBe(true)

    releaseNew(page('新区间'))
    await settle()
    expect(query.items.value[0].author).toBe('新区间')
    expect(query.loading.value).toBe(false)
  })

  it('未配置服务器：进入本机模式并展示本地队列，不当作错误', async () => {
    mocks.history.mockResolvedValueOnce({
      ok: false, server_unconfigured: true, error: '未连接服务器',
      items: [], total: 0, page: 1, pages: 1, range: '7', start: '', end: '', today: '2026-11-20',
    })
    mocks.queueDetails.mockResolvedValueOnce({
      ok: true, total: 1, pages: 1,
      items: [{ dead: false, title: '本机稿', author: '李四', reason: '', date: '2026-11-20' }],
    })
    const { query } = mountQuery()
    await settle()
    expect(query.unconfigured.value).toBe(true)
    expect(query.error.value).toBe('')
    expect(query.localItems.value).toHaveLength(1)
    expect(query.localTotal.value).toBe(1)
    expect(mocks.queueDetails).toHaveBeenCalledWith(1, 200)

    // 配好服务器后刷新：退出本机模式
    mocks.history.mockResolvedValueOnce(page('已连接'))
    query.reload()
    await settle()
    expect(query.unconfigured.value).toBe(false)
    expect(query.items.value[0].author).toBe('已连接')
  })

  it('离线且无缓存：报错之外仍拉本地队列，窗口不只剩红条', async () => {
    mocks.history.mockRejectedValueOnce(new Error('Failed to fetch'))
    mocks.queueDetails.mockResolvedValueOnce({
      ok: true, total: 2, pages: 1,
      items: [
        { dead: false, title: '待传稿', author: '张三', reason: '', date: '2026-11-20' },
        { dead: true, title: '需处理稿', author: '张三', reason: '图片缺失', date: '2026-11-19' },
      ],
    })
    const { query } = mountQuery()
    await settle()
    expect(query.error.value).toContain('Failed to fetch')
    expect(query.localItems.value).toHaveLength(2)
    expect(query.localTotal.value).toBe(2)
  })
})
