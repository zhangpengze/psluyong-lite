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
})
