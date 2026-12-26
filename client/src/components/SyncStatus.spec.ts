import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import SyncStatus from './SyncStatus.vue'
import { useConfirm } from '../composables/useConfirm'
import { api } from '../api/sidecar'

vi.mock('../api/sidecar', () => ({
  api: {
    reassignQueue: vi.fn(async () => ({ ok: true, moved: 2 })),
    queueDetails: vi.fn(async () => ({ ok: true, items: [], pages: 1 })),
  },
}))

describe('离线归属确认', () => {
  it('没有普通积压也能看到旧地址，取消不转移，明确确认后刷新', async () => {
    const wrapper = mount(SyncStatus, { props: {
      name: '张三', origins: [{ source: 'http://old', count: 2 }], target: 'http://new',
      serverOk: true, pending: 0, syncing: false, pendingBlocked: 0, deadCount: 0, unsynced: 0,
      unsyncedHint: '', blockedHint: '', blockedDetail: '',
    } })
    const { confirmState, resolveConfirm } = useConfirm()
    await wrapper.get('.status-detail-btn').trigger('click')
    const action = wrapper.get('.sd-item button')
    await action.trigger('click')
    expect(confirmState.value?.message).toContain('http://new')
    resolveConfirm(false)
    await flushPromises()
    expect(api.reassignQueue).not.toHaveBeenCalled()
    await action.trigger('click')
    resolveConfirm(true)
    await flushPromises()
    expect(api.reassignQueue).toHaveBeenCalledWith('http://old', 2, '张三', 'http://new')
    expect(wrapper.emitted('refresh')).toHaveLength(1)
    wrapper.unmount()
  })

  it('确认尚未返回时再次点击不会重复发起转移', async () => {
    let resolveConfirm!: (value: boolean) => void
    vi.mocked(api.reassignQueue).mockClear()
    const wrapper = mount(SyncStatus, { props: {
      name: '张三', origins: [{ source: 'http://old', count: 2 }], target: 'http://new',
      serverOk: true, pending: 0, syncing: false, pendingBlocked: 0, deadCount: 0, unsynced: 0,
      unsyncedHint: '', blockedHint: '', blockedDetail: '',
    } })
    const { resolveConfirm: resolvePendingConfirm } = useConfirm()

    await wrapper.get('.status-detail-btn').trigger('click')
    const action = wrapper.get<HTMLButtonElement>('.sd-item button')
    action.element.click()
    action.element.click()

    await nextTick()
    expect(action.element.disabled).toBe(true)
    resolvePendingConfirm(true)
    await flushPromises()
    expect(api.reassignQueue).toHaveBeenCalledTimes(1)
    wrapper.unmount()
  })
})
