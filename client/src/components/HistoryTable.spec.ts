import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import HistoryTable from './HistoryTable.vue'
import type { HistoryItem } from '../api/sidecar'

const item: HistoryItem = {
  id: 1,
  work_date: '2026-12-03',
  template_name: '录用模板',
  partner_name: '',
  author: '陈明',
  title: '测试标题',
  status: 'failed',
  has_image: false,
  created_at: '2026-12-03T01:00:00Z',
  error_message: 'Photoshop 模板被占用，请关闭已打开的文档后重试；错误码 -2147221008',
}

describe('HistoryTable 失败原因', () => {
  it('点击错误摘要可展开完整原文，再点收起', async () => {
    const wrapper = mount(HistoryTable, {
      props: {
        groups: [{ key: '2026-12-03', label: '今天', list: [item] }],
        dStart: '',
        dEnd: '',
      },
    })
    const error = wrapper.get('.rec-err')
    expect(error.attributes('aria-expanded')).toBe('false')
    await error.trigger('click')
    expect(wrapper.get('.rec-err').attributes('aria-expanded')).toBe('true')
    expect(wrapper.get('.rec-err').classes()).toContain('expanded')
    expect(wrapper.get('.rec-err').text()).toBe(item.error_message)
    await wrapper.get('.rec-err').trigger('click')
    expect(wrapper.get('.rec-err').attributes('aria-expanded')).toBe('false')
  })
})
