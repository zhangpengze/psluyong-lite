import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import HistoryTable from './HistoryTable.vue'
import type { HistoryItem } from '../api/sidecar'

const item: HistoryItem = {
  id: 1,
  work_date: '2026-12-03',
  template_name: '教育研究',
  partner_name: '',
  author: '陈明',
  title: '测试标题',
  status: 'failed',
  has_image: false,
  created_at: '2026-12-03T01:00:00Z',
  error_message: 'Photoshop 模板被占用，请关闭已打开的文档后重试；错误码 -2147221008',
}

describe('HistoryTable 缩略图键盘操作', () => {
  it('缩略图使用原生按钮并提供可识别名称，点击可打开大图', async () => {
    const wrapper = mount(HistoryTable, {
      props: {
        groups: [{ key: '2026-12-03', label: '今天', list: [{ ...item, status: 'success', has_image: true }] }],
        dStart: '',
        dEnd: '',
      },
    })
    const thumb = wrapper.get('.rec-thumb')
    expect(thumb.element.tagName).toBe('BUTTON')
    expect(thumb.attributes('aria-label')).toContain('大图')
    await thumb.trigger('click')
    expect(wrapper.emitted('view')).toHaveLength(1)
    await wrapper.get('.rec-title-text').trigger('dblclick')
    expect(wrapper.emitted('view')).toHaveLength(2)
    await thumb.trigger('dblclick')
    expect(wrapper.emitted('view')).toHaveLength(2)
  })
})

describe('HistoryTable 旧版非成功结果', () => {
  it('不把旧缓存中的 failed 行宣称为当前可查询的失败成果', async () => {
    const wrapper = mount(HistoryTable, {
      props: {
        groups: [{ key: '2026-12-03', label: '今天', list: [item] }],
        dStart: '',
        dEnd: '',
      },
    })
    expect(wrapper.get('.rec-status').text()).toBe('非成功成果')
    expect(wrapper.text()).toContain('原因')
  })
})
