import { afterEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import SuccessNotice from './SuccessNotice.vue'
import { closeCurrentWindow, listenAppEvent } from '../api/windowCtl'

vi.mock('../api/windowCtl', () => ({ closeCurrentWindow: vi.fn(), listenAppEvent: vi.fn() }))

describe('独立生成结果提示窗', () => {
  let wrapper: VueWrapper
  const initialTheme = document.documentElement.dataset.theme
  const initialHash = window.location.hash
  afterEach(() => {
    wrapper?.unmount()
    window.location.hash = initialHash
    if (initialTheme) document.documentElement.dataset.theme = initialTheme
    else delete document.documentElement.dataset.theme
    vi.useRealTimers()
    vi.resetAllMocks()
  })

  it.each([
    ['saved', '图片已保存'], ['synced', '录用成功'], ['queued', '等待补传'], ['duplicate', '服务器已有这条记录'],
    ['dead', '上传失败'], ['unsynced', '未同步'], ['unknown', '未同步'],
  ])('按实际状态显示 %s', (kind, text) => {
    window.location.hash = '#/success?name=' + encodeURIComponent('张 & 李') + '&kind=' + kind + '&theme=light'
    wrapper = mount(SuccessNotice)
    expect(wrapper.get('strong').text()).toBe('张 & 李')
    expect(wrapper.get('span').text()).toContain(text)
    expect(document.documentElement.dataset.theme).toBe('light')
  })

  it('连续生成时替换姓名、主题和结果，从最后一次开始计时 3.8 秒', async () => {
    vi.useFakeTimers()
    window.location.hash = '#/success?name=甲&kind=synced&theme=light'
    wrapper = mount(SuccessNotice)
    vi.advanceTimersByTime(3000)
    const [event, update] = vi.mocked(listenAppEvent).mock.calls[0]
    expect(event).toBe('success-notice-data')
    update({ name: '乙', theme: 'dark', kind: 'queued' })
    await nextTick()
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(wrapper.text()).toContain('乙已生成，等待补传')
    vi.advanceTimersByTime(3799)
    expect(closeCurrentWindow).not.toHaveBeenCalled()
    // 到点先播 180ms 退场动画，再真正请求关窗
    vi.advanceTimersByTime(1)
    expect(closeCurrentWindow).not.toHaveBeenCalled()
    vi.advanceTimersByTime(180)
    expect(closeCurrentWindow).toHaveBeenCalledTimes(1)
  })

  it('允许点击关闭', async () => {
    vi.useFakeTimers()
    wrapper = mount(SuccessNotice)
    await wrapper.get('button[aria-label="关闭提示"]').trigger('click')
    vi.advanceTimersByTime(180)
    expect(closeCurrentWindow).toHaveBeenCalledTimes(1)
  })

  it('关闭请求偶发失败时恢复按钮并在稍后重试一次', async () => {
    vi.useFakeTimers()
    vi.mocked(closeCurrentWindow)
      .mockRejectedValueOnce(new Error('temporarily unavailable'))
      .mockResolvedValueOnce(undefined)
    wrapper = mount(SuccessNotice)
    const close = wrapper.get<HTMLButtonElement>('button[aria-label="关闭提示"]')
    close.element.click()
    vi.advanceTimersByTime(180)
    await Promise.resolve()
    await Promise.resolve()
    expect(close.element.disabled).toBe(false)
    vi.advanceTimersByTime(1500)
    vi.advanceTimersByTime(180)
    await Promise.resolve()
    expect(closeCurrentWindow).toHaveBeenCalledTimes(2)
  })
})
