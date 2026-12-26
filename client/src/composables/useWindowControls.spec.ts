/**
 * 窗口位置记忆：位置没变就不能反复写配置
 *
 * 三个窗口（主/记录/设置）都会跑 startListeners，各自每 10 秒比对一次坐标。
 * 旧实现写完不回写本地快照，比对永远"不相等"→ 每个窗口每 10 秒往
 * config.json 写一次完全相同的值。叠加起来就是每分钟十几次重写，
 * 白白给"配置文件写坏"制造机会。
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'

const mocks = vi.hoisted(() => ({
  saveConfig: vi.fn(async (_patch: unknown) => ({ ok: true, config: {} })),
  getWindowRect: vi.fn(async () => [100, 200] as [number, number]),
  listenWindowMoved: vi.fn((_cb: () => void) => {}),
  restoreWindowRect: vi.fn(async (_x: number, _y: number) => {}),
  setMainAlwaysOnTop: vi.fn(async (_on: boolean) => {}),
  setMainDock: vi.fn(async (_side: string) => {}),
  dockMainNearest: vi.fn(async () => {}),
  setCloseToTray: vi.fn(async (_on: boolean) => {}),
  openWindow: vi.fn(async (_kind: string, _x: number, _y: number) => {}),
}))

vi.mock('../api/sidecar', () => ({
  api: { saveConfig: (patch: unknown) => mocks.saveConfig(patch) },
}))

vi.mock('../api/windowCtl', () => ({
  hasTauri: () => true,
  getWindowRect: () => mocks.getWindowRect(),
  listenDockChanged: () => {},
  listenWindowMoved: (cb: () => void) => mocks.listenWindowMoved(cb),
  checkAutoDock: async () => {},
  dockMainNearest: () => mocks.dockMainNearest(),
  openWindow: (kind: string, x: number, y: number) => mocks.openWindow(kind, x, y),
  restoreWindowRect: (x: number, y: number) => mocks.restoreWindowRect(x, y),
  setCloseToTray: (on: boolean) => mocks.setCloseToTray(on),
  setMainAlwaysOnTop: (on: boolean) => mocks.setMainAlwaysOnTop(on),
  setMainDock: (side: string) => mocks.setMainDock(side),
}))

import { useWindowControls } from './useWindowControls'
import { useToast } from './useToast'
import type { ClientConfig } from '../api/sidecar'

function makeCfg(): { value: ClientConfig | null } {
  return ref({ win_x: -1, win_y: -1, history_win_x: -1, history_win_y: -1 } as unknown as ClientConfig)
}

describe('useWindowControls 位置记忆', () => {
  beforeEach(() => {
    mocks.saveConfig.mockReset().mockResolvedValue({ ok: true, config: {} })
    mocks.saveConfig.mockClear()
    mocks.getWindowRect.mockClear()
    mocks.listenWindowMoved.mockClear()
    mocks.restoreWindowRect.mockClear()
    mocks.dockMainNearest.mockClear()
    mocks.setMainAlwaysOnTop.mockReset().mockResolvedValue(undefined)
    mocks.setMainDock.mockReset().mockResolvedValue(undefined)
    mocks.setCloseToTray.mockReset().mockResolvedValue(undefined)
    mocks.openWindow.mockReset().mockResolvedValue(undefined)
    useToast().toasts.value.length = 0
    // mockClear 不清实现，上一个用例改过的返回值会漏到这里
    mocks.getWindowRect.mockResolvedValue([100, 200])
    vi.useFakeTimers()
  })

  it('自动贴边只在主窗生效：记录/设置窗碰到屏边不能被吸走藏起来', () => {
    useWindowControls({ cfg: makeCfg() as never, route: ref('history') as never }).startListeners()
    useWindowControls({ cfg: makeCfg() as never, route: ref('settings') as never }).startListeners()
    expect(mocks.listenWindowMoved).not.toHaveBeenCalled()

    useWindowControls({ cfg: makeCfg() as never, route: ref('main') as never }).startListeners()
    expect(mocks.listenWindowMoved).toHaveBeenCalledTimes(1)
    // 上面三次 startListeners 各留了一个 10 秒定时器，别漏到后面的用例里
    vi.useRealTimers()
  })

  it('位置没变只写一次（不会每 10 秒重写 config.json）', async () => {
    const controls = useWindowControls({ cfg: makeCfg() as never, route: ref('main') as never })
    controls.startListeners()

    await vi.advanceTimersByTimeAsync(10_000)
    expect(mocks.saveConfig).toHaveBeenCalledTimes(1)
    expect(mocks.saveConfig).toHaveBeenCalledWith({ win_x: 100, win_y: 200 })

    // 再过一分钟（6 个周期）位置没动，就该一次都不写
    await vi.advanceTimersByTimeAsync(60_000)
    expect(mocks.saveConfig).toHaveBeenCalledTimes(1)
    vi.useRealTimers()
  })

  it('窗口真的挪了才会再写一次', async () => {
    const controls = useWindowControls({ cfg: makeCfg() as never, route: ref('main') as never })
    controls.startListeners()

    await vi.advanceTimersByTimeAsync(10_000)
    expect(mocks.saveConfig).toHaveBeenCalledTimes(1)

    mocks.getWindowRect.mockResolvedValue([300, 400])
    await vi.advanceTimersByTimeAsync(10_000)
    expect(mocks.saveConfig).toHaveBeenCalledTimes(2)
    expect(mocks.saveConfig).toHaveBeenLastCalledWith({ win_x: 300, win_y: 400 })
    vi.useRealTimers()
  })

  it('窗口偏好只有主窗能应用：记录/设置窗不能被挪到主窗坐标、也不能让主窗重新置顶', async () => {
    const cfg = {
      win_x: 300,
      win_y: 200,
      always_on_top: true,
      dock_side: 'left',
    } as unknown as ClientConfig
    for (const r of ['history', 'settings']) {
      await useWindowControls({ cfg: ref(cfg) as never, route: ref(r) as never }).applyWindowPrefs(cfg)
    }
    expect(mocks.restoreWindowRect).not.toHaveBeenCalled()
    expect(mocks.setMainAlwaysOnTop).not.toHaveBeenCalled()
    expect(mocks.setMainDock).not.toHaveBeenCalled()

    await useWindowControls({ cfg: ref(cfg) as never, route: ref('main') as never }).applyWindowPrefs(cfg)
    expect(mocks.restoreWindowRect).toHaveBeenCalledWith(300, 200)
    expect(mocks.setMainAlwaysOnTop).toHaveBeenCalledWith(true)
    vi.useRealTimers()
  })

  it.each([[-1600, 150], [300, -900], [-1, 260]])('副屏坐标 %i,%i 不当作未记录', async (win_x, win_y) => {
    const cfg = makeCfg()
    Object.assign(cfg.value!, { win_x, win_y })
    const controls = useWindowControls({ cfg: cfg as never, route: ref('main') as never })
    await controls.applyWindowPrefs(cfg.value!)
    expect(mocks.restoreWindowRect).toHaveBeenCalledWith(win_x, win_y)
    vi.useRealTimers()
  })

  it('记录窗写自己的坐标字段，不碰主窗的', async () => {
    const controls = useWindowControls({ cfg: makeCfg() as never, route: ref('history') as never })
    controls.startListeners()

    await vi.advanceTimersByTimeAsync(10_000)
    expect(mocks.saveConfig).toHaveBeenCalledWith({ history_win_x: 100, history_win_y: 200 })
    vi.useRealTimers()
  })

  it('置顶或贴边命令失败时给出提示，不留下点了没反应的假按钮', async () => {
    mocks.setMainAlwaysOnTop.mockRejectedValueOnce(new Error('denied'))
    mocks.dockMainNearest.mockRejectedValueOnce(new Error('denied'))
    const controls = useWindowControls({ cfg: makeCfg() as never, route: ref('main') as never })

    await controls.togglePin()
    expect(controls.pinned.value).toBe(false)
    const toasts = useToast().toasts.value
    expect(toasts[toasts.length - 1]?.text).toContain('窗口置顶切换失败')

    await controls.toggleDock()
    expect(toasts[toasts.length - 1]?.text).toContain('窗口贴边切换失败')
  })

  it('配置保存返回失败时不能把置顶持久化当成成功', async () => {
    mocks.saveConfig.mockResolvedValueOnce({ ok: false, config: {} } as never)
    const controls = useWindowControls({ cfg: makeCfg() as never, route: ref('main') as never })

    await controls.togglePin()

    expect(controls.pinned.value).toBe(true)
    expect(useToast().toasts.value.slice(-1)[0]?.text).toContain('未能保存设置')
  })

  it('恢复窗口偏好失败时保留真实状态并提示', async () => {
    mocks.setMainAlwaysOnTop.mockRejectedValueOnce(new Error('denied'))
    mocks.setCloseToTray.mockRejectedValueOnce(new Error('denied'))
    mocks.setMainDock.mockRejectedValueOnce(new Error('denied'))
    const cfg = {
      ...makeCfg().value,
      win_x: -1,
      win_y: -1,
      always_on_top: true,
      close_to_tray: true,
      dock_side: 'left',
    } as ClientConfig
    const controls = useWindowControls({ cfg: ref(cfg) as never, route: ref('main') as never })

    await controls.applyWindowPrefs(cfg)

    expect(controls.pinned.value).toBe(false)
    expect(controls.docked.value).toBe(false)
    expect(useToast().toasts.value.map((item) => item.text)).toEqual(expect.arrayContaining([
      expect.stringContaining('置顶设置失败'),
      expect.stringContaining('关闭到托盘设置失败'),
      expect.stringContaining('贴边设置失败'),
    ]))
  })

  it('快速连点同一个辅助窗口只发一次创建请求', async () => {
    let finish!: () => void
    mocks.openWindow.mockImplementationOnce(() => new Promise<void>((resolve) => { finish = resolve }))
    const controls = useWindowControls({ cfg: makeCfg() as never, route: ref('main') as never })

    const opening = controls.openAux('settings')
    expect(controls.settingsOpening.value).toBe(true)
    expect(controls.historyOpening.value).toBe(false)
    controls.openAux('settings')
    expect(mocks.openWindow).toHaveBeenCalledTimes(1)

    finish()
    await opening
    expect(controls.settingsOpening.value).toBe(false)
    controls.openAux('settings')
    expect(mocks.openWindow).toHaveBeenCalledTimes(2)
  })

  it('置顶和贴边请求期间进入忙碌状态并忽略后续点击', async () => {
    let finishPin!: () => void
    let finishDock!: () => void
    mocks.setMainAlwaysOnTop.mockImplementationOnce(() => new Promise<void>((resolve) => { finishPin = resolve }))
    mocks.dockMainNearest.mockImplementationOnce(() => new Promise<void>((resolve) => { finishDock = resolve }))
    const controls = useWindowControls({ cfg: makeCfg() as never, route: ref('main') as never })

    const pin = controls.togglePin()
    controls.togglePin()
    expect(controls.pinBusy.value).toBe(true)
    await Promise.resolve()
    expect(mocks.setMainAlwaysOnTop).toHaveBeenCalledTimes(1)
    finishPin()
    await pin
    expect(controls.pinBusy.value).toBe(false)

    const dock = controls.toggleDock()
    controls.toggleDock()
    expect(controls.dockBusy.value).toBe(true)
    await Promise.resolve()
    expect(mocks.dockMainNearest).toHaveBeenCalledTimes(1)
    finishDock()
    await dock
    expect(controls.dockBusy.value).toBe(false)
  })

  it('连续应用窗口偏好时按调用顺序执行，不能被旧请求的迟到响应覆盖', async () => {
    let finishFirst!: () => void
    mocks.setMainAlwaysOnTop
      .mockImplementationOnce(() => new Promise<void>((resolve) => { finishFirst = resolve }))
      .mockResolvedValueOnce(undefined)
    const controls = useWindowControls({ cfg: makeCfg() as never, route: ref('main') as never })
    const previous = { always_on_top: false, dock_side: '', close_to_tray: true } as ClientConfig
    const first = { ...previous, always_on_top: true }
    const second = { ...previous, always_on_top: false }

    void controls.applyWindowConfigDiff(previous, first)
    void controls.applyWindowConfigDiff(first, second)
    await Promise.resolve()
    expect(mocks.setMainAlwaysOnTop).toHaveBeenCalledTimes(1)
    expect(mocks.setMainAlwaysOnTop).toHaveBeenCalledWith(true)

    finishFirst()
    await vi.waitFor(() => expect(mocks.setMainAlwaysOnTop).toHaveBeenCalledTimes(2))
    expect(mocks.setMainAlwaysOnTop).toHaveBeenLastCalledWith(false)
    await vi.waitFor(() => expect(controls.pinBusy.value).toBe(false))
    expect(controls.pinned.value).toBe(false)
  })

  it('快速连续切换置顶时配置保存串行，迟到响应不能把本地状态改回旧值', async () => {
    let finishFirst!: (value: { ok: boolean; config: Record<string, never> }) => void
    let finishSecond!: (value: { ok: boolean; config: Record<string, never> }) => void
    mocks.saveConfig
      .mockImplementationOnce(() => new Promise(resolve => { finishFirst = resolve }))
      .mockImplementationOnce(() => new Promise(resolve => { finishSecond = resolve }))
    const cfg = makeCfg()
    Object.assign(cfg.value!, { always_on_top: false })
    const controls = useWindowControls({ cfg: cfg as never, route: ref('main') as never })

    const first = controls.togglePin()
    await vi.waitFor(() => expect(mocks.saveConfig).toHaveBeenCalledTimes(1))
    const second = controls.togglePin()
    await Promise.resolve()
    expect(mocks.saveConfig).toHaveBeenCalledTimes(1)
    expect(mocks.saveConfig).toHaveBeenLastCalledWith({ always_on_top: true })

    finishFirst({ ok: true, config: {} })
    await vi.waitFor(() => expect(mocks.saveConfig).toHaveBeenCalledTimes(2))
    expect(mocks.saveConfig).toHaveBeenLastCalledWith({ always_on_top: false })
    finishSecond({ ok: true, config: {} })
    await Promise.all([first, second])

    expect(cfg.value?.always_on_top).toBe(false)
    expect(controls.pinned.value).toBe(false)
  })
})
