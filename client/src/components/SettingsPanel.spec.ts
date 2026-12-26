import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import SettingsPanel from './SettingsPanel.vue'
import { useToast } from '../composables/useToast'
import { useConfirm } from '../composables/useConfirm'
import { api, type ClientConfig } from '../api/sidecar'

const CONFIG = {
  server_url: 'http://192.168.1.10:8080',
  api_key: 'secret',
  employee_name: '张三',
  ps_path: '',
  output_dir: 'D:/成品',
  backup_enabled: false,
  backup_dir: '',
  template_dir: '',
  jpg_quality: 10,
  auto_clear: true,
  last_template_id: '',
  last_partner: '',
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
  beforeEach(() => {
    toasts.value.length = 0
    vi.spyOn(api, 'status').mockRejectedValue(new Error('offline'))
  })
  afterEach(() => {
    wrapper?.unmount()
    vi.restoreAllMocks()
  })

  it('默认落在连接分组，切换到模板分组渲染导入区', async () => {
    wrapper = mount(SettingsPanel, {
      props: { config: null, serverOk: true, templates: [], ps: null },
    })
    expect(wrapper.text()).toContain('员工姓名')
    expect(wrapper.find('input[placeholder="向主管索取"]').exists()).toBe(true)

    const tabs = wrapper.findAll('nav.set-tabs button')
    expect(tabs.map((t) => t.text())).toEqual(['连接', '模板0', '生成', '保存与备份', '合作代理', '消息提醒', '窗口', '高级', '关于'])
    await tabs[1].trigger('click')
    expect(wrapper.find('.dropzone').exists()).toBe(true)
    expect(wrapper.text()).toContain('选择或拖入 PSD 文件，导入模板目录')
  })

  it('诊断服务离线时仍可查看软件版本和署名，不触发保存', async () => {
    wrapper = mount(SettingsPanel, {
      props: { config: { ...CONFIG }, serverOk: false, templates: [], ps: null },
    })
    await wrapper.get('#settings-tab-about').trigger('click')
    const panel = wrapper.get('#settings-panel-about')
    expect(panel.text()).toContain('期刊录用助手')
    expect(panel.text()).toContain('0.0.0-test')
    expect(panel.text()).toContain('山西文苑新章文化传媒有限公司')
    expect(panel.text()).toContain('软件开发者张鹏泽')
    expect(panel.get('img').attributes('src')).toBeTruthy()
    expect(wrapper.find('.save-bar').exists()).toBe(false)
  })

  it('填了服务器地址但 API Key 为空时保存被拦截并给出可执行提示', async () => {
    wrapper = mount(SettingsPanel, {
      props: { config: { ...CONFIG, api_key: '' }, serverOk: true, templates: [], ps: null },
    })
    await wrapper.get('#settings-tab-account').trigger('click')
    await wrapper.get('input[aria-label="员工姓名"]').setValue('李四')
    await wrapper.get('.save-bar button.btn').trigger('click')
    expect(toasts.value[toasts.value.length - 1]?.text).toContain('连接密钥')
    expect(wrapper.find('input[aria-label="连接密钥（API Key）"]').classes()).toContain('input-error')
    expect(wrapper.text()).toContain('请填写连接密钥（向主管索取）')
    expect(wrapper.find('.save-bar').exists()).toBe(true)
  })

  it('未填服务器时可以保存（仅本机使用），姓名仍必填', async () => {
    const saved = { ...CONFIG, server_url: '', api_key: '' }
    vi.spyOn(api, 'saveConfig').mockResolvedValue({ ok: true, config: saved })
    // 改姓名会先查未完成记录数：这里给一个空队列的成功响应
    vi.spyOn(api, 'status').mockResolvedValue({ pending: 0, dead: 0, unsynced: 0 } as never)
    wrapper = mount(SettingsPanel, {
      props: { config: { ...CONFIG, server_url: '', api_key: '' }, serverOk: false, templates: [], ps: null },
    })
    await wrapper.get('#settings-tab-account').trigger('click')
    await wrapper.get('input[aria-label="员工姓名"]').setValue('李四')
    await wrapper.get('.save-bar button.btn').trigger('click')
    await vi.waitFor(() => expect(wrapper!.emitted('saved')).toHaveLength(1))
    expect(toasts.value[toasts.value.length - 1]?.text).not.toContain('服务器地址')
  })

  it('服务器地址只有 http:// 时不能保存', async () => {
    wrapper = mount(SettingsPanel, {
      props: { config: { ...CONFIG, server_url: 'http://' }, serverOk: false, templates: [], ps: null },
    })
    await wrapper.get('#settings-tab-account').trigger('click')
    await wrapper.get('input[aria-label="员工姓名"]').setValue('李四')
    await wrapper.get('.save-bar button.btn').trigger('click')
    expect(toasts.value[toasts.value.length - 1]?.text).toContain('服务器地址')
    expect(wrapper.find('input[aria-label="服务器地址"]').classes()).toContain('input-error')
  })

  it('出厂本机地址保存时清空为仅本机使用，确认撤销后恢复所有分组', async () => {
    const saved = { ...CONFIG, server_url: '' }
    vi.spyOn(api, 'saveConfig').mockResolvedValue({ ok: true, config: saved })
    vi.spyOn(api, 'status').mockResolvedValue({ pending: 0, dead: 0, unsynced: 0 } as never)
    wrapper = mount(SettingsPanel, {
      props: { config: CONFIG, serverOk: true, templates: [], ps: null },
    })
    const tabs = wrapper.findAll('[role="tab"]')
    await wrapper.get('#settings-tab-partners').trigger('click')
    await wrapper.get('textarea').setValue('出版社')
    await tabs[0].trigger('click')
    await wrapper.get('#account-server').setValue('http://127.0.0.1:8080')
    await wrapper.get('.save-btn').trigger('click')
    await vi.waitFor(() => expect(api.saveConfig).toHaveBeenCalled())
    expect(vi.mocked(api.saveConfig).mock.calls[0][0].server_url).toBe('')
    await wrapper.get('.save-bar .link').trigger('click')
    useConfirm().resolveConfirm(true)
    await vi.waitFor(() => expect(wrapper!.find('.save-bar').exists()).toBe(false))
    await wrapper.get('#settings-tab-partners').trigger('click')
    expect((wrapper.get('textarea').element as HTMLTextAreaElement).value).toBe('')
  })

  it('服务端规范化保存值后立即回填，保存栏不会残留', async () => {
    const normalized = { ...CONFIG, server_url: 'http://192.168.1.10:8080' }
    vi.spyOn(api, 'saveConfig').mockResolvedValue({ ok: true, config: normalized })
    wrapper = mount(SettingsPanel, {
      // 姓名已填时默认落在模板页，这里显式切回连接页验证
      props: { config: { ...normalized, api_key: '' }, serverOk: true, templates: [], ps: null },
    })
    await wrapper.get('#settings-tab-account').trigger('click')
    await wrapper.get('input[aria-label="连接密钥（API Key）"]').setValue('secret')
    await wrapper.get('input[aria-label="服务器地址"]').setValue('http://192.168.1.10:8080/')
    await wrapper.get('.save-bar button.btn').trigger('click')
    await vi.waitFor(() => expect(wrapper!.emitted('saved')).toHaveLength(1))
    // 真实 App.vue 会在 saved 后用服务端返回值更新 cfg；这里模拟父组件同步
    await wrapper.setProps({ config: normalized })
    await vi.waitFor(() => expect(wrapper!.find('.save-bar').exists()).toBe(false))
    expect((wrapper.get('input[aria-label="服务器地址"]').element as HTMLInputElement).value)
      .toBe('http://192.168.1.10:8080')
    await wrapper.get('h2 button').trigger('click')
    expect(wrapper.get('[role="tabpanel"]').attributes('id')).toBe('settings-panel-templates')
  })

  it('后台更新只同步未编辑字段，不误报修改，也不覆盖员工输入', async () => {
    const cfg = { ...CONFIG, api_key: '' }
    wrapper = mount(SettingsPanel, {
      props: { config: cfg, serverOk: true, templates: [], ps: null },
    })
    await wrapper.get('#settings-tab-account').trigger('click')
    await wrapper.setProps({ config: { ...cfg, employee_name: '新姓名' } })
    const name = wrapper.get<HTMLInputElement>('[aria-label="员工姓名"]')
    expect(name.element.value).toBe('新姓名')
    expect(wrapper.find('.save-bar').exists()).toBe(false)
    await name.setValue('正在编辑')
    await wrapper.setProps({ config: { ...cfg, server_url: 'http://192.168.1.20' } })
    expect(name.element.value).toBe('正在编辑')
    expect(wrapper.get<HTMLInputElement>('#account-server').element.value).toBe('http://192.168.1.20')
    expect(wrapper.find('.save-bar').exists()).toBe(true)
  })

  it('保存请求期间继续编辑的字段不会被响应覆盖', async () => {
    const saved = { ...CONFIG, api_key: 'secret', employee_name: '张三' }
    let resolveSave!: (value: { ok: true; config: ClientConfig }) => void
    vi.spyOn(api, 'saveConfig').mockImplementation(() => new Promise((resolve) => { resolveSave = resolve }))
    wrapper = mount(SettingsPanel, {
      props: { config: { ...saved, api_key: '' }, serverOk: true, templates: [], ps: null },
    })
    await wrapper.get('#settings-tab-account').trigger('click')
    await wrapper.get('input[aria-label="连接密钥（API Key）"]').setValue('secret')
    await wrapper.get('.save-bar button.btn').trigger('click')
    await wrapper.get('input[aria-label="员工姓名"]').setValue('请求途中修改')
    resolveSave({ ok: true, config: saved })
    await vi.waitFor(() => expect(wrapper!.emitted('saved')).toHaveLength(1))
    await wrapper.setProps({ config: saved })
    expect((wrapper.get('input[aria-label="员工姓名"]').element as HTMLInputElement).value).toBe('请求途中修改')
    expect(wrapper.find('h2 button').exists()).toBe(false)
    expect(wrapper.find('.save-bar').exists()).toBe(true)
  })

  it('分组标签支持方向键、Home / End，并只有当前项进入 Tab 顺序', async () => {
    wrapper = mount(SettingsPanel, {
      props: { config: { ...CONFIG }, serverOk: true, templates: [], ps: null },
    })
    const tabs = wrapper.findAll<HTMLButtonElement>('nav.set-tabs button')
    expect(tabs.map((t) => t.attributes('tabindex'))).toEqual(tabs.map((_, i) => i === 1 ? '0' : '-1'))

    tabs[1].element.focus()
    await tabs[1].trigger('keydown', { key: 'ArrowRight' })
    expect(wrapper.findAll('nav.set-tabs button').map((t) => t.attributes('aria-selected')))
      .toEqual(tabs.map((_, i) => String(i === 2)))

    await wrapper.get('nav.set-tabs button.active').trigger('keydown', { key: 'End' })
    expect(wrapper.get('nav.set-tabs button.active').text()).toBe('关于')
    await wrapper.get('nav.set-tabs button.active').trigger('keydown', { key: 'ArrowRight' })
    expect(wrapper.get('nav.set-tabs button.active').text()).toBe('连接')
    await wrapper.get('nav.set-tabs button.active').trigger('keydown', { key: 'Home' })
    expect(wrapper.get('nav.set-tabs button.active').text()).toBe('连接')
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
