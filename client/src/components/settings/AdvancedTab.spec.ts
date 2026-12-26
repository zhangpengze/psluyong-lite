import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'

const mocks = vi.hoisted(() => ({
  toast: vi.fn(),
  detectPs: vi.fn(),
  openLogs: vi.fn(),
  saveDiagnostics: vi.fn(),
}))

vi.mock('../../api/sidecar', () => ({
  api: {
    checkEnvironment: vi.fn(async () => ({ ok: true, checks: [] })),
    detectPs: () => mocks.detectPs(),
    openLogs: () => mocks.openLogs(),
    saveDiagnostics: () => mocks.saveDiagnostics(),
  },
}))
vi.mock('../../composables/useConfirm', () => ({ useConfirm: () => ({ confirm: vi.fn(async () => true) }) }))
vi.mock('../../composables/useToast', () => ({ useToast: () => ({ toast: mocks.toast }) }))

import AdvancedTab from './AdvancedTab.vue'

const config = {
  server_url: '', api_key: '', employee_name: '', ps_path: '', output_dir: '',
  backup_enabled: false, backup_dir: '', jpg_quality: 90, auto_clear: false,
  last_template_id: '', last_partner: '', partners: [], template_dir: '',
  author_placeholder: '', title_placeholder: '', filename_rule: '', always_on_top: false,
  dock_side: '', auto_dock: false, close_to_tray: true, win_x: -1, win_y: -1,
  history_win_x: -1, history_win_y: -1, settings_win_x: -1, settings_win_y: -1,
  theme: 'dark',
}
const ps = {
  path: 'C:\\Program Files\\Adobe\\Photoshop\\Photoshop.exe', version: '2025',
  source: 'config', source_label: '手动指定', found: true, override_missing: false,
}

describe('高级设置防重复操作', () => {
  let wrapper: VueWrapper | undefined

  afterEach(() => {
    wrapper?.unmount()
    vi.clearAllMocks()
  })

  it('重新识别 Photoshop 期间不重复发送请求', async () => {
    let resolveDetect!: (value: { ok: boolean; ps: typeof ps }) => void
    mocks.detectPs.mockImplementationOnce(() => new Promise((resolve) => { resolveDetect = resolve }))
    wrapper = mount(AdvancedTab, { props: {
      form: config, ps, diag: null, templateCount: 0,
    } })

    const button = wrapper.get<HTMLButtonElement>('.ps-detect button')
    button.element.click()
    button.element.click()
    await flushPromises()
    expect(mocks.detectPs).toHaveBeenCalledTimes(1)
    expect(button.attributes('disabled')).toBeDefined()

    resolveDetect({ ok: true, ps })
    await vi.waitFor(() => expect(button.attributes('disabled')).toBeUndefined())
  })

  it('打开日志目录期间禁用按钮', async () => {
    let resolveOpen!: (value: { ok: boolean }) => void
    mocks.openLogs.mockImplementationOnce(() => new Promise((resolve) => { resolveOpen = resolve }))
    wrapper = mount(AdvancedTab, { props: {
      form: config, ps, diag: null, templateCount: 0,
    } })

    const button = wrapper.findAll<HTMLButtonElement>('.diag-row button')[2]
    button.element.click()
    button.element.click()
    await flushPromises()
    expect(mocks.openLogs).toHaveBeenCalledTimes(1)
    expect(button.attributes('disabled')).toBeDefined()

    resolveOpen({ ok: true })
    await vi.waitFor(() => expect(button.attributes('disabled')).toBeUndefined())
  })

  it('导出诊断包期间不重复打包', async () => {
    let resolveSave!: (value: { ok: boolean }) => void
    mocks.saveDiagnostics.mockImplementationOnce(() => new Promise((resolve) => { resolveSave = resolve }))
    wrapper = mount(AdvancedTab, { props: {
      form: config, ps, diag: null, templateCount: 0,
    } })

    const button = wrapper.findAll<HTMLButtonElement>('.diag-row button')[1]
    button.element.click()
    button.element.click()
    await flushPromises()
    expect(mocks.saveDiagnostics).toHaveBeenCalledTimes(1)
    expect(button.attributes('disabled')).toBeDefined()

    resolveSave({ ok: true })
    await vi.waitFor(() => expect(button.attributes('disabled')).toBeUndefined())
  })
})

describe('Photoshop 版本选择', () => {
  const installs = [
    { path: 'C:\\Program Files\\Adobe\\Adobe Photoshop 2024\\Photoshop.exe', version: '25.0.0', progid: 'Photoshop.Application.180', label: 'Adobe Photoshop 2024', source: 'scan' },
    { path: 'D:\\Program Files\\Adobe\\Adobe Photoshop CS6 (64 Bit)\\Photoshop.exe', version: '13.0.0', progid: 'Photoshop.Application.60', label: 'Adobe Photoshop CS6 (64 Bit)', source: 'uninstall' },
  ]
  const multiPs = { ...ps, installs }

  it('单版本机器不显示版本选择', () => {
    const wrapper = mount(AdvancedTab, { props: {
      form: { ...config }, ps: { ...ps, installs: [installs[0]] }, diag: null, templateCount: 0,
    } })
    expect(wrapper.find('#advanced-ps-version').exists()).toBe(false)
    wrapper.unmount()
  })

  it('多版本时列出可钉住的版本，选择写入表单', async () => {
    const form = { ...config, ps_progid: '' }
    const wrapper = mount(AdvancedTab, { props: { form, ps: multiPs, diag: null, templateCount: 0 } })
    const select = wrapper.get('#advanced-ps-version')
    const options = select.findAll('option')
    expect(options.map(o => o.attributes('value'))).toEqual(['', 'Photoshop.Application.180', 'Photoshop.Application.60'])
    expect(options[1].text()).toContain('2024')
    await select.setValue('Photoshop.Application.60')
    expect(form.ps_progid).toBe('Photoshop.Application.60')
    wrapper.unmount()
  })

  it('没有 COM 登记的绿色版不进选项', () => {
    const wrapper = mount(AdvancedTab, { props: {
      form: { ...config },
      ps: { ...ps, installs: [...installs, { path: 'E:\\PSPortable\\Photoshop.exe', version: '', progid: '', label: 'PSPortable', source: 'scan' }] },
      diag: null, templateCount: 0,
    } })
    expect(wrapper.get('#advanced-ps-version').findAll('option')).toHaveLength(3)
    wrapper.unmount()
  })

  it('钉住的版本已不在本机时如实提示', () => {
    const wrapper = mount(AdvancedTab, { props: {
      form: { ...config, ps_progid: 'Photoshop.Application.99' },
      ps: multiPs, diag: null, templateCount: 0,
    } })
    expect(wrapper.text()).toContain('已不在本机')
    wrapper.unmount()
  })
})
