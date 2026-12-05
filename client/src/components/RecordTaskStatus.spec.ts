import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import RecordTaskStatus from './RecordTaskStatus.vue'

describe('RecordTaskStatus 失败结果', () => {
  it('长错误可展开全文，并提供复制错误入口', async () => {
    const error = 'Photoshop 自动化调用失败：模板文件被占用，请关闭 PS 后重试。详细错误码 -2147221008'
    const wrapper = mount(RecordTaskStatus, {
      props: {
        busy: false,
        heartbeatStale: false,
        cancelVisible: false,
        result: { ok: false, error },
        config: null,
      },
    })

    expect(wrapper.find('.rb-msg').text()).toBe(error)
    await wrapper.get('.rb-detail-toggle').trigger('click')
    expect(wrapper.find('.rb-error-full').text()).toBe(error)
    expect(wrapper.find('.rb-copy-error').exists()).toBe(true)
  })
})
