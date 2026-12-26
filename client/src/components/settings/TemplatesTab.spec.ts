import { afterEach, describe, expect, it, vi } from 'vitest'
import { nextTick } from 'vue'
import { mount, type VueWrapper } from '@vue/test-utils'

const mocks = vi.hoisted(() => ({
  confirm: vi.fn(),
  toast: vi.fn(),
  deleteTemplate: vi.fn(),
  uploadTemplates: vi.fn(),
  openTemplateDir: vi.fn(),
  saveTemplateSettings: vi.fn(),
  journalPreset: vi.fn(),
}))

vi.mock('../../api/sidecar', () => ({
  api: {
    templateThumbnail: (id: string) => `/thumb/${id}`,
    deleteTemplate: (name: string) => mocks.deleteTemplate(name),
    uploadTemplates: (files: File[]) => mocks.uploadTemplates(files),
    openTemplateDir: () => mocks.openTemplateDir(),
    saveTemplateSettings: (name: string, journal: string, show: boolean) =>
      mocks.saveTemplateSettings(name, journal, show),
    journalPreset: (action: string, name: string, old: string) => mocks.journalPreset(action, name, old),
  },
}))
vi.mock('../../composables/useConfirm', () => ({ useConfirm: () => ({ confirm: mocks.confirm }) }))
vi.mock('../../composables/useToast', () => ({ useToast: () => ({ toast: mocks.toast }) }))

import TemplatesTab from './TemplatesTab.vue'

const TEMPLATES = [
  { id: 'a', name: '教育研究', filename: '教育研究.psd', size: 1024 },
  { id: 'b', name: '医学前沿', filename: '医学前沿.psd', size: 2048 },
]

describe('模板管理交互', () => {
  let wrapper: VueWrapper | undefined

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
    vi.clearAllMocks()
  })

  it('每个 PSD 有期刊选择和展示复选框', async () => {
    wrapper = mount(TemplatesTab, { props: {
      templates: [
        { ...TEMPLATES[0], journal: '中国烹饪', show: true },
        { ...TEMPLATES[1], journal: '', show: false },
      ], journalPresets: ['中国烹饪'], templateWarning: '',
    } })
    await nextTick()
    expect(wrapper.findAll('.tpl-journal')).toHaveLength(2)
    expect(wrapper.findAll('.tpl-show input[type="checkbox"]')).toHaveLength(2)
    expect((wrapper.get('.tpl-show input').element as HTMLInputElement).checked).toBe(true)
  })

  it('期刊预设可新增并出现在所属期刊选项中', async () => {
    mocks.journalPreset.mockResolvedValue({ ok: true, presets: ['中国烹饪'] })
    wrapper = mount(TemplatesTab, { props: { templates: TEMPLATES, templateWarning: '' } })
    await wrapper.get('.journal-preset-add input').setValue('中国烹饪')
    await wrapper.get('.journal-preset-add').trigger('submit')
    expect(mocks.journalPreset).toHaveBeenCalledWith('add', '中国烹饪', '')
  })

  it('删除确认和请求期间阻止重复删除与上传', async () => {
    let resolveConfirm!: (value: boolean) => void
    let resolveDelete!: (value: { ok: boolean }) => void
    mocks.confirm.mockImplementationOnce(() => new Promise<boolean>((resolve) => { resolveConfirm = resolve }))
    mocks.deleteTemplate.mockImplementationOnce(() => new Promise<{ ok: boolean }>((resolve) => { resolveDelete = resolve }))
    wrapper = mount(TemplatesTab, { props: { templates: TEMPLATES, templateWarning: '' } })

    const button = wrapper.get<HTMLButtonElement>('.tpl-del')
    button.element.click()
    button.element.click()
    await nextTick()

    expect(mocks.confirm).toHaveBeenCalledTimes(1)
    expect(wrapper.get('.dropzone').attributes('aria-disabled')).toBe('true')
    expect(button.attributes('disabled')).toBeDefined()

    resolveConfirm(true)
    await vi.waitFor(() => expect(mocks.deleteTemplate).toHaveBeenCalledTimes(1))
    resolveDelete({ ok: true })
    await vi.waitFor(() => expect(wrapper!.emitted('templates-changed')).toHaveLength(1))
    expect(mocks.deleteTemplate).toHaveBeenCalledTimes(1)
  })

  it('目录不存在时显示真实警告，不再伪装成没有模板', () => {
    wrapper = mount(TemplatesTab, {
      props: { templates: [], templateWarning: '模板目录不存在，请到设置里填写正确的路径' },
    })

    expect(wrapper.text()).toContain('模板目录不存在')
    expect(wrapper.get('.result.warn').text()).toContain('重新检查')
  })

  it('加载失败时显示错误和重试入口，不误报成用户还没导入模板', async () => {
    wrapper = mount(TemplatesTab, {
      props: { templates: [], templatesLoaded: false, templateError: '本地服务正在重启' },
    })

    expect(wrapper.get('[role="alert"]').text()).toContain('期刊列表加载失败')
    expect(wrapper.text()).not.toContain('还没有模板')
    await wrapper.get('[role="alert"] button').trigger('click')
    expect(wrapper.emitted('templates-changed')).toHaveLength(1)
  })

  it('首次加载尚未返回时不伪装成空模板目录', () => {
    wrapper = mount(TemplatesTab, {
      props: { templates: [], templatesLoaded: false },
    })

    expect(wrapper.text()).toContain('正在读取本机模板')
    expect(wrapper.text()).not.toContain('还没有模板')
  })

  it('打开模板目录期间禁用按钮，避免重复弹窗', async () => {
    let resolveOpen!: (value: { ok: boolean }) => void
    mocks.openTemplateDir.mockImplementationOnce(() => new Promise((resolve) => { resolveOpen = resolve }))
    wrapper = mount(TemplatesTab, { props: { templates: [], templateWarning: '' } })

    const button = wrapper.get<HTMLButtonElement>('.tpl-foot button')
    button.element.click()
    button.element.click()
    await nextTick()

    expect(mocks.openTemplateDir).toHaveBeenCalledTimes(1)
    expect(button.attributes('disabled')).toBeDefined()
    expect(button.text()).toContain('正在打开')
    resolveOpen({ ok: true })
    await vi.waitFor(() => expect(button.attributes('disabled')).toBeUndefined())
  })
})
