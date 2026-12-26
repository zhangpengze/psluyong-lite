import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { defineComponent, h } from 'vue'
import { mount, type VueWrapper } from '@vue/test-utils'

const mocks = vi.hoisted(() => ({
  saveConfig: vi.fn(),
  broadcastEvent: vi.fn(async () => {}),
}))

vi.mock('../api/sidecar', () => ({ api: { saveConfig: mocks.saveConfig } }))
vi.mock('../api/windowCtl', () => ({ broadcastEvent: mocks.broadcastEvent }))

import { useTheme } from './useTheme'
import { useToast } from './useToast'

describe('主题切换持久化', () => {
  let wrapper: VueWrapper | undefined

  beforeEach(() => {
    mocks.saveConfig.mockReset()
    mocks.broadcastEvent.mockClear()
    useToast().toasts.value.length = 0
    document.documentElement.dataset.theme = 'dark'
  })

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    // 防止上一例临时插入的抑制过渡 style 残留影响后续用例
    document.documentElement.querySelectorAll('style').forEach((s) => s.remove())
  })

  function mountTheme() {
    let state!: ReturnType<typeof useTheme>
    const Host = defineComponent({
      setup() {
        state = useTheme()
        return () => h('div')
      },
    })
    wrapper = mount(Host)
    return state
  }

  it('主题切换时临时禁用过渡并在下一帧恢复，避免全屏涂抹', async () => {
    const state = mountTheme()
    // beforeEach 已设 data-theme=dark，切到 light 即插入抑制过渡的 style
    state.applyTheme('light')
    expect(document.documentElement.querySelector('style')?.textContent).toContain('transition:none !important')
    expect(document.documentElement.dataset.theme).toBe('light')
    // 下一帧后 style 被移除
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))
    expect(document.documentElement.querySelector('style')).toBeNull()

    // 同一主题重复 applyTheme 不插入抑制 style
    state.applyTheme('light')
    expect(document.documentElement.querySelector('style')).toBeNull()
  })

  it('只有服务端确认保存后才广播新主题', async () => {
    mocks.saveConfig.mockResolvedValue({ ok: true, config: {} })
    const state = mountTheme()
    state.applyTheme('light')

    expect(await state.toggleTheme()).toBe(true)

    expect(state.preference.value).toBe('dark')
    expect(state.theme.value).toBe('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(mocks.broadcastEvent).toHaveBeenCalledWith('config-changed', { theme: 'dark' })
  })

  it.each([
    ['业务失败', () => Promise.resolve({ ok: false, config: {}, error: '磁盘只读' })],
    ['请求异常', () => Promise.reject(new Error('offline'))],
  ])('%s时恢复原主题并提示', async (_name, save) => {
    mocks.saveConfig.mockImplementationOnce(save)
    const state = mountTheme()
    state.applyTheme('light')

    expect(await state.toggleTheme()).toBe(false)

    expect(state.preference.value).toBe('light')
    expect(state.theme.value).toBe('light')
    expect(document.documentElement.dataset.theme).toBe('light')
    expect(useToast().toasts.value.slice(-1)[0]?.text).toContain('主题保存失败')
    expect(mocks.broadcastEvent).not.toHaveBeenCalled()
  })

  it('保存尚未返回时连续点击不会重复保存或来回切换', async () => {
    let finish!: (value: unknown) => void
    mocks.saveConfig.mockImplementationOnce(() => new Promise((resolve) => { finish = resolve }))
    const state = mountTheme()
    state.applyTheme('light')

    const first = state.toggleTheme()
    await state.toggleTheme()

    expect(state.themeSaving.value).toBe(true)
    expect(state.theme.value).toBe('dark')
    expect(mocks.saveConfig).toHaveBeenCalledTimes(1)

    finish({ ok: true, config: {} })
    await first
    expect(state.themeSaving.value).toBe(false)
    expect(mocks.saveConfig).toHaveBeenCalledTimes(1)
    expect(mocks.broadcastEvent).toHaveBeenCalledWith('config-changed', { theme: 'dark' })
  })
})
