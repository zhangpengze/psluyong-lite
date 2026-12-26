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

  it('离线且无缓存时用温和离线横幅，不报红条、不误导去主窗找记录', () => {
    const wrapper = mount(HistoryStates, {
      props: {
        loading: false,
        error: '连不上服务器，请检查服务地址与网络',
        emptyTotal: false,
        emptyFiltered: false,
        custom: false,
        range: 'all',
        employeeName: '张三',
      },
    })

    expect(wrapper.find('.result.warn').exists()).toBe(true)
    expect(wrapper.find('.result.fail').exists()).toBe(false)
    expect(wrapper.text()).toContain('本机生成不受影响')
    expect(wrapper.text()).toContain('记录会先保存在本机')
    expect(wrapper.text()).not.toContain('可在主窗查看')
    expect(wrapper.text()).not.toContain('暂时无法读取服务器记录')
  })
})
