import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import { nextTick } from 'vue'
import PartnerField from './PartnerField.vue'
import { api } from '../api/sidecar'

describe('PartnerField', () => {
  afterEach(() => vi.restoreAllMocks())

  it('手动名称保存期间禁用选择框并忽略重复提交', async () => {
    let finish!: (value: { ok: true; partners: string[] }) => void
    const addPartner = vi.spyOn(api, 'addPartner').mockImplementationOnce(
      () => new Promise(resolve => { finish = resolve }),
    )
    const wrapper = mount(PartnerField, {
      props: { modelValue: '', partners: [], inherited: false, disabled: false },
    })

    const select = wrapper.get('select')
    ;(select.element as HTMLSelectElement).value = '\n'
    await select.trigger('change')
    const input = wrapper.get('input')
    await input.setValue('新合作代理')
    await input.trigger('keydown', { key: 'Enter' })
    await nextTick()

    expect(addPartner).toHaveBeenCalledTimes(1)
    const pendingSelect = wrapper.get<HTMLSelectElement>('select')
    expect(pendingSelect.element.disabled).toBe(true)
    expect(wrapper.text()).toContain('正在加入')
    pendingSelect.element.dispatchEvent(new Event('change', { bubbles: true }))
    expect(addPartner).toHaveBeenCalledTimes(1)

    finish({ ok: true, partners: ['新合作代理'] })
    await flushPromises()
    expect(wrapper.get<HTMLSelectElement>('select').element.disabled).toBe(false)
    expect(wrapper.emitted('saved')?.[0]).toEqual([['新合作代理']])
  })
})
