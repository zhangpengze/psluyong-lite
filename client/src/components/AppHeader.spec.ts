import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import AppHeader from './AppHeader.vue'
import { PRODUCT_NAME } from '../constants'
import { useToast } from '../composables/useToast'

const mocks = vi.hoisted(() => ({
  windowAction: vi.fn(async (_action: string) => {}),
}))

vi.mock('../api/windowCtl', () => ({
  windowAction: (action: string) => mocks.windowAction(action),
}))

/** 迁移冒烟：头部从 App 拆出后，入口/窗口控件/状态点与事件流不变 */
describe('AppHeader（拆分后）', () => {
  beforeEach(() => {
    mocks.windowAction.mockReset().mockResolvedValue(undefined)
    useToast().toasts.value.length = 0
  })

  it('未配置服务器时显示本机模式，不冒充在线也不渲染成故障', () => {
    const wrapper = mount(AppHeader, {
      props: { serverOk: true, needsServer: true, pinned: false, docked: false, theme: 'dark', hasWindowCtl: true },
    })
    expect(wrapper.get('.dot').text()).toBe('本机模式')
    expect(wrapper.get('.dot').classes()).not.toContain('on')
  })
  it('记录 / 设置入口各自发 open-aux', async () => {
    const wrapper = mount(AppHeader, {
      props: { serverOk: true, pinned: false, docked: false, theme: 'dark', hasWindowCtl: true },
    })
    const btns = wrapper.findAll('button.icon-btn')
    await btns[0].trigger('click')
    await btns[1].trigger('click')
    expect(wrapper.emitted('open-aux')?.map((e) => e[0])).toEqual(['history', 'settings'])
  })

  it('hasWindowCtl=false 时隐藏置顶/贴边；主题按钮说明点下去的结果', () => {
    const wrapper = mount(AppHeader, {
      props: { serverOk: false, pinned: false, docked: false, theme: 'dark', hasWindowCtl: false },
    })
    expect(wrapper.findAll('button.icon-btn')).toHaveLength(4) // 记录 / 设置 / 主题 / 更多
    expect(wrapper.get('button[aria-label="切换到浅色主题"]').attributes('title')).toBe('切换到浅色主题')
    // 离线状态点带文字说明
    expect(wrapper.get('.dot').text()).toBe('离线')
    expect(wrapper.get('.dot').classes()).toContain('off')
  })

  it('窄窗标题被省略号截断时，仍能从 title 悬停看到全名', () => {
    const wrapper = mount(AppHeader, {
      props: { serverOk: true, pinned: false, docked: false, theme: 'dark', hasWindowCtl: true },
    })
    const title = wrapper.get('.h-title')
    expect(title.text()).toBe(PRODUCT_NAME)
    expect(title.attributes('title')).toBe(PRODUCT_NAME)
  })

  it('置顶 / 贴边 / 主题切换各发自己的事件', async () => {
    const wrapper = mount(AppHeader, {
      props: { serverOk: true, pinned: true, docked: false, theme: 'light', hasWindowCtl: true },
    })
    await wrapper.get('button[aria-label="取消置顶"]').trigger('click')
    await wrapper.get('button[aria-label="贴边隐藏"]').trigger('click')
    await wrapper.get('button[aria-label="切换到深色主题"]').trigger('click')
    expect(wrapper.emitted('toggle-pin')).toHaveLength(1)
    expect(wrapper.emitted('toggle-dock')).toHaveLength(1)
    expect(wrapper.emitted('toggle-theme')).toHaveLength(1)
    // 在线状态点没有文字，只靠颜色类表达
    expect(wrapper.get('.dot').text()).toBe('')
    expect(wrapper.get('.dot').classes()).toContain('on')
  })

  it('置顶和贴边请求期间禁用对应按钮，避免只有视觉可点但内部忽略', async () => {
    const wrapper = mount(AppHeader, {
      props: {
        serverOk: true, pinned: false, docked: false, theme: 'dark', hasWindowCtl: true,
        pinBusy: true, dockBusy: true,
      },
    })
    const pin = wrapper.get('button[aria-label="置顶窗口"]')
    const dock = wrapper.get('button[aria-label="贴边隐藏"]')
    expect(pin.attributes('disabled')).toBeDefined()
    expect(pin.attributes('aria-busy')).toBe('true')
    expect(dock.attributes('disabled')).toBeDefined()
    await pin.trigger('click')
    await dock.trigger('click')
    expect(wrapper.emitted('toggle-pin')).toBeUndefined()
    expect(wrapper.emitted('toggle-dock')).toBeUndefined()
  })

  it('打开辅助窗期间禁用入口，避免重复点击只由内部静默忽略', async () => {
    const wrapper = mount(AppHeader, {
      props: {
        serverOk: true, pinned: false, docked: false, theme: 'dark', hasWindowCtl: true,
        historyOpening: true,
      },
    })
    const history = wrapper.get('button[aria-label="打开我的录用记录"]')
    expect(history.attributes('disabled')).toBeDefined()
    expect(history.attributes('aria-busy')).toBe('true')
    await history.trigger('click')
    expect(wrapper.emitted('open-aux')).toBeUndefined()
  })

  it('最小化失败时恢复按钮并提示，不能留下无反馈的假操作', async () => {
    mocks.windowAction.mockRejectedValueOnce(new Error('denied'))
    const wrapper = mount(AppHeader, {
      props: { serverOk: true, pinned: false, docked: false, theme: 'dark', hasWindowCtl: true },
    })
    const minimize = wrapper.get('button[aria-label="最小化"]')
    await minimize.trigger('click')
    await flushPromises()
    expect(minimize.attributes('disabled')).toBeUndefined()
    expect(useToast().toasts.value.slice(-1)[0]?.text).toContain('窗口最小化失败')
  })
})
