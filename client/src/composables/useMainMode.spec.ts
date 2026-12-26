import { proxyRefs, ref } from 'vue'
import { mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { AUTO_FOLD, useMainMode } from './useMainMode'

function setup() {
  let controls!: ReturnType<typeof useMainMode>
  const wrapper = mount({
    setup() {
      controls = useMainMode(ref('main'), ref(false), ref(false))
      return {}
    },
    template: '<div />',
  })
  return { vm: proxyRefs(controls), unmount: () => wrapper.unmount() }
}

describe('主窗收纳', () => {
  afterEach(() => {
    vi.useRealTimers()
    localStorage.clear()
  })

  it('重新启动后恢复悬浮条，展开后仍为紧凑模式', async () => {
    const first = setup()
    await first.vm.switchMode('compact')
    await first.vm.switchMode('float')
    first.unmount()
    const next = setup()
    await next.vm.restoreMode()
    expect(next.vm.mode).toBe('float')
    await next.vm.expand()
    expect(next.vm.mode).toBe('compact')
    next.unmount()
  })

  it('默认不自动收纳；开启后交互可取消计时', async () => {
    vi.useFakeTimers()
    const w = setup()
    w.vm.autoFold()
    await vi.advanceTimersByTimeAsync(3100)
    expect(w.vm.mode).toBe('standard')
    localStorage.setItem(AUTO_FOLD, 'true')
    w.vm.autoFold()
    w.vm.cancelFold()
    await vi.advanceTimersByTimeAsync(3100)
    expect(w.vm.mode).toBe('standard')
    w.vm.autoFold()
    await vi.advanceTimersByTimeAsync(3000)
    expect(w.vm.mode).toBe('float')
    w.unmount()
  })

  it('重复触发自动收纳只保留最后一个计时器', async () => {
    vi.useFakeTimers()
    localStorage.setItem(AUTO_FOLD, 'true')
    const w = setup()

    w.vm.autoFold()
    await vi.advanceTimersByTimeAsync(2000)
    w.vm.autoFold()
    await vi.advanceTimersByTimeAsync(1500)

    expect(w.vm.mode).toBe('standard')
    await vi.advanceTimersByTimeAsync(1500)
    expect(w.vm.mode).toBe('float')
    w.unmount()
  })
})
