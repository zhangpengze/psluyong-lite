import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import HistoryStates from './HistoryStates.vue'

function mountState(emptyTotal: boolean, employeeName = '张三') {
  return mount(HistoryStates, {
    props: {
      loading: false,
      error: '',
      emptyTotal,
      emptyFiltered: false,
      custom: false,
      range: 'all',
      employeeName,
    },
  })
}

describe('HistoryStates', () => {
  it('未配置姓名时优先提示去设置，而不是误报“还没有记录”', () => {
    const wrapper = mountState(true, '')
    expect(wrapper.text()).toContain('先填写姓名')
    expect(wrapper.text()).not.toContain('此日期范围内暂无录用记录')
    expect(wrapper.find('button').text()).toContain('去设置')
  })

  it('姓名已配置且确实没有记录时保留原有空态', () => {
    const wrapper = mountState(true)
    expect(wrapper.text()).toContain('此日期范围内暂无录用记录')
  })
})
