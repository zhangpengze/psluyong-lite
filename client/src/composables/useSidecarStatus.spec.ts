/**
 * 只有主窗补传（item 14）
 *
 * 三个窗口各跑一份 App.vue → 各跑一份这个 composable → 启动时全都 flushQueue。
 * 同一批积压被同时提交两三遍：5xx 的记录被各记一次失败，MAX_ATTEMPTS 提前
 * 用完，本该还能重试的记录被提前丢进死信；失败的尝试数、耗时统计也跟着虚高。
 *
 * 这里盯的是"接线"：判定函数（utils/windowRole）写对了没用，只要少写一个
 * `if (!ownsQueue(...)) return`，bug 就原样回来。
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h, ref } from 'vue'
import { mount, type VueWrapper } from '@vue/test-utils'

const mocks = vi.hoisted(() => ({
  status: vi.fn(),
  templates: vi.fn(),
  visibleTemplates: vi.fn(),
  flushQueue: vi.fn(),
  history: vi.fn(),
  retryDead: vi.fn(),
  dicts: vi.fn(),
  toast: vi.fn(),
  confirm: vi.fn(async () => true),
}))

vi.mock('../api/sidecar', () => ({
  api: {
    status: () => mocks.status(),
    templates: () => mocks.templates(),
    visibleTemplates: () => mocks.visibleTemplates(),
    flushQueue: () => mocks.flushQueue(),
    history: (days: string) => mocks.history(days),
    retryDead: () => mocks.retryDead(),
    dicts: () => mocks.dicts(),
  },
}))

vi.mock('./useToast', () => ({ useToast: () => ({ toast: mocks.toast }) }))
vi.mock('./useConfirm', () => ({ useConfirm: () => ({ confirm: mocks.confirm }) }))

import { useSidecarStatus } from './useSidecarStatus'

function statusPayload(over: Record<string, unknown> = {}) {
  return {
    config: { theme: 'dark', server_url: 'http://192.168.1.10:8080' },
    server_reachable: true,
    com_available: true,
    ps: null,
    pending: 2,
    dead: 0,
    pending_blocked: 0,
    blocked_reason: '',
    unsynced: 0,
    busy: false,
    config_recovered: '',
    ...over,
  }
}

const flushPayload = { ok: true, sent: 1, skipped: 0, lost: 0, remaining: 0, dead: 0, blocked: 0, block_reason: '' }
const wrappers: VueWrapper[] = []

function mountStatus(route: string, applyTheme = vi.fn()) {
  let status!: ReturnType<typeof useSidecarStatus>
  const Host = defineComponent({
    setup() {
      status = useSidecarStatus({
        theme: ref<'dark' | 'light'>('dark'),
        applyTheme,
        route: ref(route),
      })
      return () => h('div')
    },
  })
  wrappers.push(mount(Host))
  if (!status) throw new Error('composable 没有被调用')
  return status
}

beforeEach(() => {
  mocks.status.mockResolvedValue(statusPayload())
  mocks.flushQueue.mockResolvedValue(flushPayload)
  mocks.history.mockResolvedValue({ ok: true, items: [], total: 0 })
  mocks.dicts.mockResolvedValue({ ok: true, grouped: { partner: [] } })
})

afterEach(() => {
  for (const wrapper of wrappers.splice(0)) wrapper.unmount()
  vi.clearAllMocks()
  vi.useRealTimers()
})

describe('补传只由主窗发起', () => {
  it('主窗照常补传，数字跟着刷新', async () => {
    const st = mountStatus('main')

    await st.flushQueue()

    expect(mocks.flushQueue).toHaveBeenCalledTimes(1)
    expect(st.pending.value).toBe(0)
  })

  it('补传期间去重，过期状态不能改回补传前的数量', async () => {
    const st = mountStatus('main')
    let resolve!: (value: unknown) => void
    mocks.status.mockImplementationOnce(() => new Promise(r => { resolve = r }))
    const old = st.refreshStatus()
    await Promise.all([st.flushQueue(), st.flushQueue(true)])
    resolve(statusPayload({ pending: 5 }))
    await old
    expect(mocks.flushQueue).toHaveBeenCalledTimes(1)
    expect(st.pending.value).toBe(0)
    expect(st.syncing.value).toBe(false)
    expect(mocks.history).toHaveBeenCalledWith('today')
  })

  it('缺图转死信不能显示补传成功，重试失败也要有反馈', async () => {
    const st = mountStatus('main')
    mocks.flushQueue.mockResolvedValueOnce({ ...flushPayload, sent: 0, lost: 1, dead: 1 })
    await st.flushQueue()
    expect(mocks.toast).toHaveBeenCalledWith(expect.stringContaining('需人工处理'), 'warning')
    mocks.retryDead.mockResolvedValueOnce({ ...flushPayload, sent: 0, restored: 0, failed: 1, dead: 1 })
    await st.retryDead()
    expect(mocks.toast).toHaveBeenCalledWith(expect.stringContaining('无法恢复'), 'warning')
    expect(mocks.history).not.toHaveBeenCalled()
  })

  it('重新上传确认尚未返回时连续点击不会重复确认', async () => {
    const st = mountStatus('main')
    let resolveConfirm!: (value: boolean) => void
    mocks.confirm.mockImplementationOnce(() => new Promise<boolean>(resolve => { resolveConfirm = resolve }))
    const first = st.retryDead()
    const second = st.retryDead()

    expect(mocks.confirm).toHaveBeenCalledTimes(1)
    resolveConfirm(true)
    await Promise.all([first, second])
    expect(mocks.retryDead).toHaveBeenCalledTimes(1)
  })

  it('记录窗不补传', async () => {
    const st = mountStatus('history')

    await st.flushQueue()

    // 数字交给 /status 轮询，这里只管"别往服务器写"
    expect(mocks.flushQueue).not.toHaveBeenCalled()
  })

  it('设置窗也不补传', async () => {
    const st = mountStatus('settings')

    await st.flushQueue()

    expect(mocks.flushQueue).not.toHaveBeenCalled()
  })
})

it('保存的深色与初始值相同也要应用一次，轮询时不重复设置', async () => {
  const apply = vi.fn()
  const st = mountStatus('main', apply)
  await st.refreshStatus()
  await st.refreshStatus(true)
  expect(apply).toHaveBeenCalledWith('dark')
  expect(apply).toHaveBeenCalledTimes(1)
})

describe('合作代理名单刷新', () => {
  it('请求失败或业务失败时保留旧名单', async () => {
    const st = mountStatus('main')
    mocks.dicts.mockResolvedValueOnce({ ok: true, grouped: { partner: ['甲', '乙'] } })
    await st.refreshDicts()
    expect(st.partners.value).toEqual(['甲', '乙'])

    mocks.dicts.mockRejectedValueOnce(new Error('offline'))
    await st.refreshDicts()
    expect(st.partners.value).toEqual(['甲', '乙'])

    mocks.dicts.mockResolvedValueOnce({ ok: false, grouped: { partner: [] } })
    await st.refreshDicts()
    expect(st.partners.value).toEqual(['甲', '乙'])
  })

  it('较慢的旧响应不能覆盖后发的新名单', async () => {
    const st = mountStatus('main')
    let resolveOld!: (value: unknown) => void
    mocks.dicts.mockImplementationOnce(() => new Promise(resolve => { resolveOld = resolve }))
      .mockResolvedValueOnce({ ok: true, grouped: { partner: ['新名单'] } })

    const old = st.refreshDicts()
    await st.refreshDicts()
    resolveOld({ ok: true, grouped: { partner: ['旧名单'] } })
    await old

    expect(st.partners.value).toEqual(['新名单'])
  })
})

describe('今日数只由主窗拉（托盘气泡只有主窗在用）', () => {
  it('主窗按业务日取总数，不受第一页条数限制', async () => {
    const st = mountStatus('main')
    mocks.history.mockResolvedValueOnce({ ok: true, items: [{}], total: 72 })

    await st.refreshToday()

    expect(mocks.history).toHaveBeenCalledWith('today')
    expect(st.todayCount.value).toBe(72)
  })

  it('辅助窗不拉', async () => {
    const st = mountStatus('history')

    await st.refreshToday()

    expect(mocks.history).not.toHaveBeenCalled()
  })
})

describe('轮询里的"服务器恢复后自动补传"', () => {
  it('重复启动不会叠加定时器或恢复监听', async () => {
    vi.useFakeTimers()
    const st = mountStatus('main')
    st.startPolling()
    st.startPolling()

    await vi.advanceTimersByTimeAsync(60_000)
    expect(mocks.status).toHaveBeenCalledTimes(1)

    mocks.status.mockClear()
    window.dispatchEvent(new Event('online'))
    window.dispatchEvent(new Event('pageshow'))
    await vi.advanceTimersByTimeAsync(0)
    expect(mocks.status).toHaveBeenCalledTimes(2)
  })

  it('持续在线也补传，失败后退避，配置受阻时暂停', async () => {
    vi.useFakeTimers()
    const st = mountStatus('main')
    await st.refreshStatus()
    mocks.flushQueue.mockResolvedValue({ ...flushPayload, sent: 0, remaining: 2 })
    st.startPolling()
    await vi.advanceTimersByTimeAsync(180_000)
    expect(mocks.flushQueue).toHaveBeenCalledTimes(2)
    mocks.status.mockResolvedValue(statusPayload({ pending_blocked: 1, blocked_reason: 'HTTP 401: Unauthorized' }))
    await vi.advanceTimersByTimeAsync(120_000)
    expect(mocks.flushQueue).toHaveBeenCalledTimes(2)
  })

  it('模板获取失败不会被状态请求抹掉，下轮恢复模板', async () => {
    vi.useFakeTimers()
    const st = mountStatus('main')
    mocks.visibleTemplates.mockRejectedValueOnce(new Error('加载失败')).mockResolvedValue({ ok: true, items: [{ id: 'a' }] })
    await st.refreshTemplates()
    await st.refreshStatus()
    expect(st.templateError.value).toBe('加载失败')
    st.startPolling()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(st.templateError.value).toBe('')
    expect(st.templates.value[0].id).toBe('a')
  })

  it('模板目录警告单独保留，不混成网络加载失败', async () => {
    const st = mountStatus('main')
    mocks.visibleTemplates.mockResolvedValueOnce({
      ok: true,
      items: [],
      template_dir: 'D:/模板',
      warning: '模板目录不存在，请到设置里填写正确的路径',
    })

    await st.refreshTemplates()

    expect(st.templateWarning.value).toContain('模板目录不存在')
    expect(st.templateError.value).toBe('')

    mocks.visibleTemplates.mockResolvedValueOnce({ ok: true, items: [], template_dir: 'D:/模板' })
    await st.refreshTemplates()
    expect(st.templateWarning.value).toBe('')
  })

  it('记录窗即使发现服务器恢复也不补传', async () => {
    vi.useFakeTimers()
    mocks.status.mockResolvedValue(statusPayload({ server_reachable: false }))
    const st = mountStatus('history')
    await st.refreshStatus(true) // 先记下"离线"
    expect(st.serverOk.value).toBe(false)

    st.startPolling()
    mocks.status.mockResolvedValue(statusPayload({ server_reachable: true, pending: 3 }))
    await vi.advanceTimersByTimeAsync(60_000)

    expect(mocks.flushQueue).not.toHaveBeenCalled()
  })

  it('主窗发现服务器恢复就补传', async () => {
    vi.useFakeTimers()
    mocks.status.mockResolvedValue(statusPayload({ server_reachable: false }))
    const st = mountStatus('main')
    await st.refreshStatus(true)

    st.startPolling()
    mocks.status.mockResolvedValue(statusPayload({ server_reachable: true, pending: 3 }))
    await vi.advanceTimersByTimeAsync(60_000)

    expect(mocks.flushQueue).toHaveBeenCalledTimes(1)
  })
})
