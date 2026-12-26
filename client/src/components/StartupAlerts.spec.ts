import { describe, expect, it } from 'vitest'
import { mount } from '@vue/test-utils'
import StartupAlerts from './StartupAlerts.vue'

describe('启动提示', () => {
  it('模板目录不可用显示目录提示，并允许重新检查', async () => {
    const wrapper = mount(StartupAlerts, {
      props: {
        loadError: '',
        configured: true,
        comAvailable: true,
        comError: '',
        psMissing: false,
        route: 'main',
        templateError: '',
        templateWarning: '模板目录不存在，请到设置里填写正确的路径',
      },
    })

    expect(wrapper.get('[role="status"]').text()).toContain('模板目录不存在')
    expect(wrapper.text()).not.toContain('期刊列表更新失败')
    await wrapper.get('[role="status"] button').trigger('click')
    expect(wrapper.emitted('reload')).toHaveLength(1)
  })

  it('真实加载失败优先于目录警告', () => {
    const wrapper = mount(StartupAlerts, {
      props: {
        loadError: '',
        configured: true,
        comAvailable: true,
        comError: '',
        psMissing: false,
        route: 'main',
        templateError: '本地服务正在重启',
        templateWarning: '模板目录不存在',
      },
    })

    expect(wrapper.text()).toContain('期刊列表更新失败')
    expect(wrapper.text()).not.toContain('模板目录不存在')
  })
})
