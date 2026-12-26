import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import ToastHost from './ToastHost.vue'
import { useToast } from '../composables/useToast'

describe('全局提示', () => {
  const { toasts, toast, dismiss } = useToast()
  let wrapper: VueWrapper | undefined

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    for (const item of [...toasts.value]) {
      dismiss(item.id)
    }
  })

  it('点击提示即可立即关闭', async () => {
    const id = toast('已复制', 'success', 0)
    wrapper = mount(ToastHost)
    await nextTick()

    expect(wrapper.get('.toast').text()).toContain('已复制')
    await wrapper.get('.toast').trigger('click')

    expect(wrapper.find('.toast').exists()).toBe(false)
    expect(toasts.value.some((item) => item.id === id)).toBe(false)
  })

  it('键盘可用 Enter 或空格关闭提示', async () => {
    const first = toast('键盘关闭一', 'info', 0)
    const second = toast('键盘关闭二', 'info', 0)
    wrapper = mount(ToastHost)
    await nextTick()

    await wrapper.findAll('.toast')[0].trigger('keydown', { key: 'Enter' })
    expect(toasts.value.some((item) => item.id === first)).toBe(false)

    await wrapper.findAll('.toast')[0].trigger('keydown', { key: ' ' })
    expect(toasts.value.some((item) => item.id === second)).toBe(false)
  })
})
