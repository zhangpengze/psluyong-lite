import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import SettingsPanel from './SettingsPanel.vue'
import { useToast } from '../composables/useToast'
import { api, type ClientConfig } from '../api/sidecar'

const CONFIG = {
  server_url: 'http://192.168.1.10:8080',
  api_key: 'secret',
  employee_name: '张三',
  ps_path: '',
  output_dir: '',
  template_dir: '',
  jpg_quality: 10,
  auto_clear: true,
  last_template_id: '',
  last_partner: '',
  last_author: '',
  partners: [],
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
} as ClientConfig

/** 迁移冒烟：SettingsPanel 拆出五个分组子组件后，分组切换与保存栏行为不变 */
describe('SettingsPanel（拆分后）', () => {
  let wrapper: VueWrapper | undefined
  const { toasts } = useToast()
  beforeEach(() => { toasts.value.length = 0 })
  afterEach(() => {
    wrapper?.unmount()
    vi.restoreAllMocks()
  })

  it('默认落在账号分组，切换到模板分组渲染上传区', async () => {
    wrapper = mount(SettingsPanel, {
      props: { config: null, serverOk: true, templates: [], ps: null },
    })
    expect(wrapper.text()).toContain('你的姓名')
    expect(wrapper.find('input[placeholder="向主管索取"]').exists()).toBe(true)

    const tabs = wrapper.findAll('nav.set-tabs button')
    expect(tabs.map((t) => t.text())).toEqual(['账号', '模板0', '生成', '窗口', '高级'])
    await tabs[1].trigger('click')
    expect(wrapper.find('.dropzone').exists()).toBe(true)
    expect(wrapper.text()).toContain('点击选择 PSD 文件，或拖拽到此处')
  })

  it('API Key 为空时保存被拦截并给出可执行提示', async () => {
    wrapper = mount(SettingsPanel, {
      props: { config: { ...CONFIG, api_key: '' }, serverOk: true, templates: [], ps: null },
    })
    await wrapper.get('input[aria-label="你的姓名"]').setValue('李四')
    await wrapper.get('.save-bar button.btn').trigger('click')
    expect(toasts.value[toasts.value.length - 1]?.text).toContain('API Key')
    expect(wrapper.find('input[aria-label="API Key"]').classes()).toContain('input-error')
    expect(wrapper.text()).toContain('请填写 API Key（向主管索取）')
    expect(wrapper.find('.save-bar').exists()).toBe(true)
  })

  it('服务器地址只有 http:// 时不能保存', async () => {
    wrapper = mount(SettingsPanel, {
      props: { config: { ...CONFIG, server_url: 'http://' }, serverOk: false, templates: [], ps: null },
    })
    await wrapper.get('input[aria-label="你的姓名"]').setValue('李四')
    await wrapper.get('.save-bar button.btn').trigger('click')
    expect(toasts.value[toasts.value.length - 1]?.text).toContain('服务器地址')
    expect(wrapper.find('input[aria-label="服务器地址"]').classes()).toContain('input-error')
  })

  it('服务端规范化保存值后立即回填，保存栏不会残留', async () => {
    const normalized = { ...CONFIG, server_url: 'http://192.168.1.10:8080' }
    vi.spyOn(api, 'saveConfig').mockResolvedValue({ ok: true, config: normalized })
    wrapper = mount(SettingsPanel, {
      // 姓名/地址/Key 齐全时默认落在模板页，这里显式验证账号页
      props: { config: { ...normalized, api_key: '' }, serverOk: true, templates: [], ps: null },
    })
    await wrapper.get('input[aria-label="API Key"]').setValue('secret')
    await wrapper.get('input[aria-label="服务器地址"]').setValue('http://192.168.1.10:8080/')
    await wrapper.get('.save-bar button.btn').trigger('click')
    await vi.waitFor(() => expect(wrapper!.emitted('saved')).toHaveLength(1))
    // 真实 App.vue 会在 saved 后用服务端返回值更新 cfg；这里模拟父组件同步
    await wrapper.setProps({ config: normalized })
    await vi.waitFor(() => expect(wrapper!.find('.save-bar').exists()).toBe(false))
    expect((wrapper.get('input[aria-label="服务器地址"]').element as HTMLInputElement).value)
      .toBe('http://192.168.1.10:8080')
  })

  it('保存请求期间继续编辑的字段不会被响应覆盖', async () => {
    const saved = { ...CONFIG, api_key: 'secret', employee_name: '张三' }
    let resolveSave!: (value: { ok: true; config: ClientConfig }) => void
    vi.spyOn(api, 'saveConfig').mockImplementation(() => new Promise((resolve) => { resolveSave = resolve }))
    wrapper = mount(SettingsPanel, {
      props: { config: { ...saved, api_key: '' }, serverOk: true, templates: [], ps: null },
    })
    await wrapper.get('input[aria-label="API Key"]').setValue('secret')
    await wrapper.get('.save-bar button.btn').trigger('click')
    await wrapper.get('input[aria-label="你的姓名"]').setValue('请求途中修改')
    resolveSave({ ok: true, config: saved })
    await vi.waitFor(() => expect(wrapper!.emitted('saved')).toHaveLength(1))
    await wrapper.setProps({ config: saved })
    expect((wrapper.get('input[aria-label="你的姓名"]').element as HTMLInputElement).value).toBe('请求途中修改')
    expect(wrapper.find('.save-bar').exists()).toBe(true)
  })

  it('没有未保存改动时保存栏不出现（config 还没到时同理）', () => {
    wrapper = mount(SettingsPanel, {
      props: { config: null, serverOk: false, templates: [], ps: null },
    })
    expect(wrapper.find('.save-bar').exists()).toBe(false)
    // config 为 null 时 dirty 恒 false：改了输入框也不出保存栏（与拆分前一致）
    expect(wrapper.find('input[placeholder="例如：张三"]').exists()).toBe(true)
  })
})
