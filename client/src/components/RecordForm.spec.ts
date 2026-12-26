import { afterEach, describe, expect, it, vi } from 'vitest'
import { api } from '../api/sidecar'
import { mount, flushPromises, type VueWrapper } from '@vue/test-utils'
import RecordForm from './RecordForm.vue'
import RecordTaskStatus from './RecordTaskStatus.vue'
import type { TemplateItem } from '../api/sidecar'

const TEMPLATE: TemplateItem = { id: 't1', name: '基于深度学习', filename: 'a.psd', size: 2048 }

/** 迁移冒烟：RecordForm 拆出 useExportTask / useRecordDraft / RecordTaskStatus 后行为不变 */
describe('RecordForm（拆分后）', () => {
  let wrapper: VueWrapper | undefined
  afterEach(() => {
    wrapper?.unmount()
    localStorage.removeItem('psluyong-lite.draft.record')
    vi.restoreAllMocks()
  })

  it('模板列表晚到时恢复草稿的模板，不套用上次生成的模板或作者', async () => {
    localStorage.setItem('psluyong-lite.draft.record', JSON.stringify({
      template_id: 'draft', author: '', title: '未完成', partner: '',
    }))
    wrapper = mount(RecordForm, {
      props: { config: { last_template_id: 't1', last_author: '旧作者' } as never,
        templates: [], templatesLoaded: false, partners: [], ready: true },
    })
    await wrapper.setProps({ templates: [TEMPLATE, { ...TEMPLATE, id: 'draft' }], templatesLoaded: true })
    expect(wrapper.get<HTMLSelectElement>('select').element.value).toBe('draft')
    expect(wrapper.get<HTMLInputElement>('[aria-label="作者"]').element.value).toBe('')
    await wrapper.setProps({ templates: [TEMPLATE] })
    expect(wrapper.get<HTMLSelectElement>('select').element.value).toBe('')
    expect(wrapper.get('.form-hint').text()).toContain('重新选择')
  })

  it('不同员工独立恢复自己的草稿', async () => {
    const open = (name: string) => mount(RecordForm, {
      props: { config: { employee_name: name, server_url: 'server' } as never,
        templates: [TEMPLATE], partners: [], ready: true },
    })
    const first = open('甲')
    await first.get('#record-title').setValue('甲的草稿')
    first.unmount()
    const second = open('乙')
    expect(second.get<HTMLInputElement>('#record-title').element.value).toBe('')
    second.unmount()
    const again = open('甲')
    expect(again.get<HTMLInputElement>('#record-title').element.value).toBe('甲的草稿')
    again.unmount()
    localStorage.clear()
  })

  it('选择已有合作代理不重复保存，手填确认后自动加入预设并通知主窗', async () => {
    const partners = ['甲方', '乙方', '新合作代理']
    const add = vi.spyOn(api, 'addPartner').mockResolvedValue({ ok: true, partners })
    wrapper = mount(RecordForm, {
      props: { config: null, templates: [TEMPLATE], partners: ['甲方', '乙方'], ready: true },
    })
    const select = wrapper.get<HTMLSelectElement>('[aria-label="合作代理（选填）"]')
    expect(select.text()).toContain('甲方')
    await select.setValue('乙方')
    expect(add).not.toHaveBeenCalled()
    await select.setValue('\n')
    const input = wrapper.get<HTMLInputElement>('[aria-label="手动填写合作代理"]')
    await input.setValue('新合作代理')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(add).toHaveBeenCalledTimes(1)
    expect(add).toHaveBeenCalledWith('新合作代理')
    expect(wrapper.emitted('partners-changed')).toEqual([[partners]])
  })

  it('历史回填不自动生成，原模板缺失时刷新列表也不代选', async () => {
    const submit = vi.spyOn(api, 'exportImage')
    wrapper = mount(RecordForm, {
      props: { config: null, templates: [TEMPLATE], partners: [], ready: true },
    })
    window.dispatchEvent(new CustomEvent('refill-record', {
      detail: { title: '旧标题', author: '陈明', partner_name: '', template_name: '不存在' },
    }))
    await wrapper.setProps({ templates: [{ ...TEMPLATE }] })
    expect(wrapper.get<HTMLInputElement>('[aria-label="标题"]').element.value).toBe('旧标题')
    expect(wrapper.get<HTMLSelectElement>('select').element.value).toBe('')
    expect(wrapper.get('.form-hint').text()).toContain('重新选择')
    expect(wrapper.get('button.btn').attributes('disabled')).toBeDefined()
    expect(submit).not.toHaveBeenCalled()
  })

  it('自动化不可用时保留输入并拦截回车，恢复后可提交', async () => {
    const submit = vi.spyOn(api, 'exportImage')
    wrapper = mount(RecordForm, {
      props: { config: null, templates: [TEMPLATE], partners: [], ready: true, comUnavailable: true },
    })
    await wrapper.get('#record-author').setValue('李明')
    const title = wrapper.get<HTMLInputElement>('#record-title')
    await title.setValue('测试文章')
    await title.trigger('keydown', { key: 'Enter' })
    expect(submit).not.toHaveBeenCalled()
    expect(wrapper.get('button.btn').attributes('disabled')).toBeDefined()
    await wrapper.setProps({ comUnavailable: false })
    expect(title.element.value).toBe('测试文章')
    expect(wrapper.get('button.btn').attributes('disabled')).toBeUndefined()
  })

  it('超长标题保留全文并阻止回车生成，修正后可提交', async () => {
    const submit = vi.spyOn(api, 'exportImage')
    wrapper = mount(RecordForm, {
      attachTo: document.body,
      props: { config: null, templates: [TEMPLATE], partners: [], ready: true },
    })
    await wrapper.get('#record-author').setValue('李明')
    const field = wrapper.get<HTMLInputElement>('#record-title')
    expect(field.attributes('maxlength')).toBeUndefined()
    await field.setValue('文'.repeat(110))
    await field.trigger('keydown', { key: 'Enter' })
    expect(submit).not.toHaveBeenCalled()
    expect(field.element.value.length).toBe(110)
    expect(wrapper.get('button.btn').text()).toContain('标题最多 100 字')
    await field.setValue('文'.repeat(100))
    expect(wrapper.get('button.btn').attributes('disabled')).toBeUndefined()
  })

  it('拼音选词不切焦点，填写作者后回车进入标题', async () => {
    wrapper = mount(RecordForm, {
      attachTo: document.body,
      props: { config: null, templates: [TEMPLATE], partners: [], ready: true },
    })
    const author = wrapper.get<HTMLInputElement>('[aria-label="作者"]')
    await author.setValue('张三')
    author.element.focus()
    await author.trigger('keydown', { key: 'Enter', isComposing: true })
    expect(document.activeElement).toBe(author.element)
    await author.trigger('keydown', { key: 'Enter' })
    expect(document.activeElement).toBe(wrapper.get('[aria-label="标题"]').element)
  })

  it('配置没配完时主按钮变「去配置」入口，点击发 need-settings', async () => {
    wrapper = mount(RecordForm, {
      props: {
        config: null,
        templates: [],
        partners: [],
        ready: false,
        missing: ['姓名'],
        missingDetail: '姓名',
      },
    })
    const btn = wrapper.get('button.btn')
    expect(btn.text()).toContain('去配置：姓名')
    expect(btn.attributes('title')).toContain('还差：姓名')
    await btn.trigger('click')
    expect(wrapper.emitted('need-settings')).toHaveLength(1)
  })

  it('填全表单后提交：本地服务不可达时落到失败结果条，busy 成对回 false', async () => {
    vi.spyOn(api, 'exportImage').mockRejectedValue(new Error('本地服务正在重启，请稍后重试'))
    wrapper = mount(RecordForm, {
      props: { config: null, templates: [], partners: [], ready: true },
    })
    // 单模板到达时自动选中（与拆分前同一 watch 语义：props 变化才触发）
    await wrapper.setProps({ templates: [TEMPLATE] })
    await flushPromises()
    await wrapper.get('[aria-label="作者"]').setValue('李四')
    await wrapper.get('[aria-label="标题"]').setValue('基于深度学习的图像分割方法研究')
    const btn = wrapper.get('button.btn')
    expect(btn.attributes('disabled')).toBeUndefined()
    await btn.trigger('click')
    // fetch 失败的时机取决于环境，轮询等待失败结果条出现
    await vi.waitFor(() => expect(wrapper!.find('.rbar.fail').exists()).toBe(true), { timeout: 3000 })
    expect(wrapper.find('.rb-msg').text()).toContain('结果未知')
    expect(wrapper.find('.rb-msg').attributes('title')).toContain('本地服务正在重启')
    expect(wrapper.find('.rbar').text()).toContain('打开成品文件夹')
    await vi.waitFor(() => {
      const busyEvents = wrapper!.emitted('busy-change')?.map((e) => e[0]) ?? []
      expect(busyEvents).toContain(true)
      expect(busyEvents[busyEvents.length - 1]).toBe(false)
    }, { timeout: 3000 })
  })

  it('配置齐、模板确实为空时主按钮变「导入 PSD 模板」，点击发 need-settings', async () => {
    wrapper = mount(RecordForm, {
      props: {
        config: null,
        templates: [],
        partners: [],
        ready: true,
        templatesLoaded: true,
      },
    })
    const btn = wrapper.get('button.btn')
    expect(btn.text()).toContain('导入 PSD 模板')
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.attributes('title')).toContain('还没有模板')
    await btn.trigger('click')
    expect(wrapper.emitted('need-settings')).toHaveLength(1)
  })

  it('模板还没拉到时不会误报"没有模板"：仍显示生成按钮且禁用', () => {
    wrapper = mount(RecordForm, {
      props: {
        config: null,
        templates: [],
        partners: [],
        ready: true,
        templatesLoaded: false,
      },
    })
    const btn = wrapper.get('button.btn')
    expect(btn.text()).toContain('生成录用')
    expect(btn.attributes('disabled')).toBeDefined()
  })

  it('记住的模板已删除时清除失效选择，并自动选中唯一可用模板', async () => {
    wrapper = mount(RecordForm, {
      props: {
        config: { last_template_id: 'deleted-template' } as never,
        templates: [],
        partners: [],
        ready: true,
        templatesLoaded: true,
      },
    })
    await wrapper.setProps({ templates: [TEMPLATE] })
    await flushPromises()

    const select = wrapper.get('select[aria-label="选择期刊"]').element as HTMLSelectElement
    expect(select.value).toBe(TEMPLATE.id)
    expect(wrapper.find('.form-hint').text()).toContain('原期刊的模板已删除')
  })

  it('模板列表已加载但当前选择失效时，禁用按钮说明需要重新选择期刊', async () => {
    wrapper = mount(RecordForm, {
      props: {
        config: { last_template_id: 'deleted-template' } as never,
        templates: [TEMPLATE, { ...TEMPLATE, id: 't2', name: '第二个模板' }],
        partners: [],
        ready: true,
        templatesLoaded: true,
      },
    })
    await flushPromises()
    expect(wrapper.get('button.btn').attributes('disabled')).toBeDefined()
    expect(wrapper.get('.form-hint').text()).toContain('请重新选择期刊')
  })

  it('清空标题保留作者，焦点回到标题，按钮提示缺项', async () => {
    wrapper = mount(RecordForm, {
      attachTo: document.body,
      props: { config: null, templates: [TEMPLATE], partners: [], ready: true },
    })
    await wrapper.get('select').setValue('t1')
    const author = wrapper.get<HTMLInputElement>('[aria-label="作者"]')
    const title = wrapper.get<HTMLInputElement>('[aria-label="标题"]')
    await author.setValue('李四')
    await title.setValue('长'.repeat(90))
    expect(wrapper.get('.ctl-suffix').text()).toBe('90/100')
    await wrapper.get('[aria-label="清空标题"]').trigger('click')
    expect(document.activeElement).toBe(title.element)
    expect(title.element.value).toBe('')
    expect(author.element.value).toBe('李四')
    expect(wrapper.find('.ctl-suffix').exists()).toBe(false)
    expect(wrapper.get('button.btn .missing-hint').text()).toBe('请填写标题')
  })

  it('作者和标题为空时，禁用按钮旁说明还需要填写的内容', async () => {
    wrapper = mount(RecordForm, {
      props: { config: null, templates: [TEMPLATE], partners: [], ready: true, templatesLoaded: true },
    })
    await wrapper.get('select[aria-label="选择期刊"]').setValue('t1')
    expect(wrapper.get('.form-hint').text()).toContain('请填写作者和标题')
  })

  it('状态条已独立成 RecordTaskStatus；主按钮不再挂快捷键键帽', () => {
    wrapper = mount(RecordForm, {
      props: { config: null, templates: [], partners: [], ready: true },
    })
    expect(wrapper.findComponent(RecordTaskStatus).exists()).toBe(true)
    // 未生成时结果条不渲染
    expect(wrapper.find('.rbar').exists()).toBe(false)
    expect(wrapper.find('button.btn kbd').exists()).toBe(false)
  })

  it('后台同步期间不误展开主窗，最终同步成功后才触发自动收纳', async () => {
    const syncing = {
      ok: true, finished: true, task_id: 'task-1',
      image_path: 'D:/期刊投稿/李四.jpg', image_name: '李四.jpg',
      warnings: [], duration_ms: 1200, uploaded: false, queued: false,
      dead_lettered: false, duplicate: false, record_id: null,
      local_complete: true, syncing: true, upload_message: '后台同步中',
    }
    const synced = {
      ...syncing, uploaded: true, local_complete: false, syncing: false,
      record_id: 101, upload_message: '',
    }
    vi.spyOn(api, 'exportImage').mockResolvedValue({ ok: true, task_id: 'task-1', state: 'started' })
    vi.spyOn(api, 'exportStatus')
      .mockResolvedValueOnce(syncing as never)
      .mockResolvedValueOnce(synced as never)
    vi.spyOn(api, 'saveConfig').mockResolvedValue({ ok: true, config: {} as never })

    wrapper = mount(RecordForm, {
      props: {
        config: {
          employee_name: '张三', server_url: 'http://192.168.1.10:8080',
          auto_clear: false,
        } as never,
        templates: [TEMPLATE], partners: [], ready: true,
      },
    })
    await wrapper.get('select[aria-label="选择期刊"]').setValue(TEMPLATE.id)
    await wrapper.get('[aria-label="作者"]').setValue('李四')
    await wrapper.get('[aria-label="标题"]').setValue('测试稿件')
    await wrapper.get('button.btn').trigger('click')

    await vi.waitFor(() => expect(wrapper!.find('.rb-sync').text()).toBe('同步中'))
    expect(wrapper.emitted('attention')).toBeUndefined()
    expect(wrapper.emitted('fold')).toBeUndefined()

    await (wrapper.vm as unknown as { refreshDelivery: () => Promise<void> }).refreshDelivery()
    await flushPromises()
    expect(wrapper.find('.rb-sync').text()).toBe('已同步')
    expect(wrapper.emitted('fold')).toHaveLength(1)
    expect(wrapper.emitted('attention')).toBeUndefined()
  })
})
