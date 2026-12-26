import { afterEach, describe, expect, it, vi } from 'vitest'
import { reactive } from 'vue'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import FirstRunWizard from './FirstRunWizard.vue'
import { api, type ClientConfig } from '../api/sidecar'

function makeForm(over: Partial<ClientConfig> = {}): ClientConfig {
  return {
    server_url: 'http://192.168.1.10:8080/',
    api_key: 'secret',
    employee_name: '张三',
    ps_path: '',
    output_dir: 'D:/期刊投稿',
    backup_enabled: false,
    backup_dir: '',
    jpg_quality: 10,
    auto_clear: true,
    last_template_id: '',
    last_partner: '',
    partners: [],
    template_dir: '',
    author_placeholder: '{{作者}}',
    title_placeholder: '{{标题}}',
    filename_rule: 'author_title',
    always_on_top: false,
    dock_side: '',
    auto_dock: true,
    close_to_tray: true,
    win_x: -1,
    win_y: -1,
    history_win_x: -1,
    history_win_y: -1,
    settings_win_x: -1,
    settings_win_y: -1,
    theme: 'dark',
    ...over,
  }
}

describe('新手引导真实流程', () => {
  let wrapper: VueWrapper | undefined

  function button(text: string) {
    const found = wrapper?.findAll('.wizard-foot button').find(item => item.text() === text)
    expect(found, `未找到按钮：${text}`).toBeTruthy()
    return found!
  }

  afterEach(() => {
    wrapper?.unmount()
    vi.restoreAllMocks()
  })

  it('用当前表单测试连接和本机环境，全部通过后按已验证状态完成', async () => {
    const form = reactive(makeForm())
    const test = vi.spyOn(api, 'testConfig').mockResolvedValue({
      ok: true,
      result: { level: 'ok', message: '连接成功', server_reachable: true, key_ok: true },
    })
    const check = vi.spyOn(api, 'checkEnvironment').mockResolvedValue({
      ok: true,
      checks: [
        { name: '目录', ok: true, message: '输出目录可写' },
        { name: 'Photoshop', ok: true, message: '自动化连接已验证' },
      ],
    })
    wrapper = mount(FirstRunWizard, { props: { form, templateCount: 2, saving: false } })

    await button('下一步（未填服务器则本机使用）').trigger('click')
    await flushPromises()
    expect(test).toHaveBeenCalledWith('http://192.168.1.10:8080', 'secret')
    expect(wrapper.get('.wizard-head li[aria-current="step"]').text()).toContain('保存与备份')

    await button('检查电脑环境').trigger('click')
    await flushPromises()
    expect(check).toHaveBeenCalledWith({
      scope: 'local',
      paths: {
        ps_path: '',
        output_dir: 'D:/期刊投稿',
        backup_enabled: false,
        backup_dir: '',
      },
    })
    expect(wrapper.text()).toContain('本机环境检查通过')
    await button('保存并查看模板').trigger('click')
    expect(wrapper.emitted('finish')).toEqual([[true]])
  })

  it('Photoshop 检查失败时不谎报通过，仍允许仅保存并进入后续处理', async () => {
    const form = reactive(makeForm())
    vi.spyOn(api, 'testConfig').mockResolvedValue({
      ok: true,
      result: { level: 'ok', message: '连接成功', server_reachable: true, key_ok: true },
    })
    vi.spyOn(api, 'checkEnvironment').mockResolvedValue({
      ok: true,
      checks: [
        { name: '目录', ok: true, message: '输出目录可写' },
        { name: 'Photoshop', ok: false, message: '自动化连接失败' },
      ],
    })
    wrapper = mount(FirstRunWizard, { props: { form, templateCount: 0, saving: false } })

    await button('下一步（未填服务器则本机使用）').trigger('click')
    await flushPromises()
    await button('检查电脑环境').trigger('click')
    await flushPromises()

    expect(wrapper.text()).toContain('请核对检查结果')
    expect(wrapper.text()).not.toContain('本机环境检查通过')
    expect(wrapper.text()).toContain('环境尚未就绪')
    await button('仅保存设置').trigger('click')
    expect(wrapper.emitted('finish')).toEqual([[false]])
  })

  it('检查请求返回前路径被修改，旧结果必须作废并退回上一步', async () => {
    const form = reactive(makeForm())
    let resolveCheck!: (value: {
      ok: boolean
      checks: { name: string; ok: boolean; message: string }[]
    }) => void
    vi.spyOn(api, 'testConfig').mockResolvedValue({
      ok: true,
      result: { level: 'ok', message: '连接成功', server_reachable: true, key_ok: true },
    })
    vi.spyOn(api, 'checkEnvironment').mockImplementation(() => new Promise((resolve) => {
      resolveCheck = resolve
    }))
    wrapper = mount(FirstRunWizard, { props: { form, templateCount: 0, saving: false } })

    await button('下一步（未填服务器则本机使用）').trigger('click')
    await flushPromises()
    await button('检查电脑环境').trigger('click')
    expect(wrapper.text()).toContain('正在检查目录和 Photoshop')

    form.output_dir = 'E:/新的成品目录'
    await flushPromises()
    expect(wrapper.get('.wizard-head li[aria-current="step"]').text()).toContain('保存与备份')

    resolveCheck({
      ok: true,
      checks: [
        { name: '目录', ok: true, message: '旧路径通过' },
        { name: 'Photoshop', ok: true, message: '自动化连接已验证' },
      ],
    })
    await flushPromises()
    expect(wrapper.text()).not.toContain('旧路径通过')
    expect(wrapper.emitted('finish')).toBeUndefined()
  })

  it('第一步输入时不会因监听刷新被拉回并抢走焦点，修正后旧错误立即消失', async () => {
    const form = reactive(makeForm({ api_key: '' }))
    wrapper = mount(FirstRunWizard, {
      attachTo: document.body,
      props: { form, templateCount: 0, saving: false },
    })

    await button('下一步（未填服务器则本机使用）').trigger('click')
    expect(wrapper.get('.wizard-error').text()).toContain('连接密钥')
    const key = wrapper.get<HTMLInputElement>('input[aria-label="连接密钥（API Key）"]')
    key.element.focus()
    await key.setValue('secret')
    await flushPromises()

    expect(document.activeElement).toBe(key.element)
    expect(wrapper.find('.wizard-error').exists()).toBe(false)
    expect(wrapper.get('.wizard-head li[aria-current="step"]').text()).toContain('员工与服务器')
  })

  it('第二步修正目录后清除旧错误，不需要重新提交一次才消失', async () => {
    const form = reactive(makeForm({ output_dir: 'relative-output' }))
    vi.spyOn(api, 'testConfig').mockResolvedValue({
      ok: true,
      result: { level: 'ok', message: '连接成功', server_reachable: true, key_ok: true },
    })
    wrapper = mount(FirstRunWizard, { props: { form, templateCount: 0, saving: false } })

    await button('下一步（未填服务器则本机使用）').trigger('click')
    await flushPromises()
    await button('检查电脑环境').trigger('click')
    expect(wrapper.get('.wizard-error').text()).toContain('成品保存目录')

    await wrapper.get('input[aria-label="成品保存目录"]').setValue('D:/新的成品目录')
    expect(wrapper.find('.wizard-error').exists()).toBe(false)
    expect(wrapper.get('input[aria-label="成品保存目录"]').attributes('aria-invalid')).not.toBe('true')
  })
})

