import { afterEach, describe, expect, it } from 'vitest'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { nextTick } from 'vue'
import ConfirmDialog from './ConfirmDialog.vue'
import { useConfirm } from '../composables/useConfirm'

/**
 * 确认框的键盘契约：打开就把焦点收进弹窗（否则回车会重开后台动作），
 * Esc 取消，关闭后焦点还原，Tab 不跑出遮罩。
 */
describe('ConfirmDialog 键盘焦点', () => {
  const { confirm, resolveConfirm } = useConfirm()
  let wrapper: VueWrapper | undefined

  afterEach(() => {
    resolveConfirm(false)
    wrapper?.unmount()
    wrapper = undefined
    document.body.innerHTML = ''
  })

  it('打开时聚焦取消键；Shift+Tab 绕到确认键；Esc 取消并还原焦点', async () => {
    const trigger = document.createElement('button')
    document.body.appendChild(trigger)
    trigger.focus()

    wrapper = mount(ConfirmDialog, { attachTo: document.body })
    const opened = confirm({ title: '取消这次生成', message: '中断后不会恢复' })
    await nextTick()
    await flushPromises()

    const buttons = wrapper.findAll('button')
    const cancel = buttons[0]
    const ok = buttons[1]
    expect(document.activeElement).toBe(cancel.element)

    // 焦点在第一个（取消）时 Shift+Tab 应该绕到最后一个，而不是跑进遮罩后的页面
    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Tab', shiftKey: true }))
    expect(document.activeElement).toBe(ok.element)

    window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await nextTick()
    await flushPromises()
    expect(await opened).toBe(false)
    expect(document.activeElement).toBe(trigger)
  })
})
