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
}))

vi.mock('../api/sidecar', () => ({
  api: { history: (r: string, s: string, e: string, p: number, size: number) => mocks.history(r, s, e, p, size) },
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
      query = useHistoryQuery({ version: () => version.value, onStats: () => {} })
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
    mocks.history.mockReset()
    mocks.history.mockResolvedValue(page('初始'))
    vi.useFakeTimers()
  })
  afterEach(() => {
    vi.useRealTimers()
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
})
