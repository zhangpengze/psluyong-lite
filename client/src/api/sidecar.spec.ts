import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from './sidecar'

describe('sidecar 请求缓存策略', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('状态与历史等 GET 明确禁用浏览器缓存，避免配置更新后读到旧状态', async () => {
    const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
      async () => new Response(JSON.stringify({ ok: true }), { status: 200 }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await api.status()
    await api.history('today')

    expect(fetchMock).toHaveBeenCalledTimes(2)
    for (const [, init] of fetchMock.mock.calls) {
      expect(init?.cache).toBe('no-store')
    }
  })

  it('环境识别与补传请求都有超时，不能把忙碌状态永久卡住', async () => {
    const fetchMock = vi.fn<(input: RequestInfo | URL, init?: RequestInit) => Promise<Response>>(
      async () => new Response(JSON.stringify({ ok: true, sent: 0, skipped: 0, lost: 0, remaining: 0, dead: 0 }), { status: 200 }),
    )
    vi.stubGlobal('fetch', fetchMock)

    await api.detectPs()
    await api.flushQueue()
    await api.retryDead()

    expect(fetchMock).toHaveBeenCalledTimes(3)
    for (const [, init] of fetchMock.mock.calls) {
      expect(init?.signal).toBeInstanceOf(AbortSignal)
    }
  })
})
