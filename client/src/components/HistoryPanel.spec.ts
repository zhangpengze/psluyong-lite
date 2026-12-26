import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, type ClientConfig } from '../api/sidecar'
import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import HistoryPanel from './HistoryPanel.vue'
import HistoryStates from './HistoryStates.vue'
import HistoryTable from './HistoryTable.vue'

/** 迁移冒烟：HistoryPanel 拆出 useHistoryQuery + 三个子组件后状态机不变 */
describe('HistoryPanel（拆分后）', () => {
  let wrapper: VueWrapper | undefined
  beforeEach(() => {
    localStorage.clear()
    vi.spyOn(api, 'history').mockRejectedValue(new Error('offline'))
  })
  afterEach(() => {
    wrapper?.unmount()
    vi.restoreAllMocks()
  })

  it('首帧显示骨架屏；sidecar 连不上时落进错误态（可重新加载）', async () => {
    wrapper = mount(HistoryPanel, {
      props: { version: 0, config: null, templates: [], partners: [] },
    })
    expect(wrapper.find('.skeleton').exists()).toBe(true)

    // load() 请求失败 -> 温和离线横幅（失败时机取决于环境，轮询等待）
    await vi.waitFor(() => expect(wrapper!.find('.result.warn').exists()).toBe(true), { timeout: 3000 })
    expect(wrapper.findComponent(HistoryStates).exists()).toBe(true)
    expect(wrapper.text()).toContain('重新加载')

    // 错误态下不渲染记录表
    expect(wrapper.findComponent(HistoryTable).exists()).toBe(false)
  })

  it('错误态点重新加载立即回到加载态，不先误闪成空列表', async () => {
    let finish!: (value: Awaited<ReturnType<typeof api.history>>) => void
    wrapper = mount(HistoryPanel, {
      props: { version: 0, config: null, templates: [], partners: [] },
    })
    await vi.waitFor(() => expect(wrapper!.find('.result.warn').exists()).toBe(true), { timeout: 3000 })
    vi.mocked(api.history).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    await wrapper.get('.result.warn button').trigger('click')
    expect(wrapper.find('.skeleton').exists()).toBe(true)
    expect(wrapper.find('.result.warn').exists()).toBe(false)
    finish(result)
    await flushPromises()
  })

  it('筛选生效时出现「清除筛选」，点一下把所属期刊、期刊时间、代理筛选及搜索词一起还原', async () => {
    wrapper = mount(HistoryPanel, {
      props: { version: 0, config: null, templates: [], partners: [] },
    })
    const search = wrapper.find('input[placeholder^="搜索作者"]')
    await search.setValue('张')
    const selects = wrapper.findAll('.fchip')
    await selects[2].setValue('甲社')
    expect(wrapper.find('.rf-clear').exists()).toBe(true)

    await wrapper.get('.rf-clear').trigger('click')
    expect((search.element as HTMLInputElement).value).toBe('')
    expect(selects.map((s) => (s.element as HTMLSelectElement).value)).toEqual(['', '', ''])
    expect(wrapper.find('.rf-clear').exists()).toBe(false)
  })

  it('打开成品文件夹请求未返回时连续点击只触发一次', async () => {
    let finish!: (value: { ok: boolean }) => void
    const open = vi.spyOn(api, 'openFolder').mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    wrapper = mount(HistoryPanel, {
      props: { version: 0, config: { employee_name: '测试员工', server_url: 'https://example.test', output_dir: 'D:/期刊投稿' } as ClientConfig, templates: [], partners: [] },
    })
    const button = wrapper.get<HTMLButtonElement>('.folder-link')
    button.element.click()
    button.element.click()
    await flushPromises()

    expect(open).toHaveBeenCalledTimes(1)
    expect(button.element.disabled).toBe(true)
    finish({ ok: true })
    await flushPromises()
    expect(button.element.disabled).toBe(false)
  })

  it('搜索回到列表顶部，清空后可继续输入，输入法选词时 Esc 不清空', async () => {
    wrapper = mount(HistoryPanel, {
      attachTo: document.body,
      props: { version: 0, config: null, templates: [], partners: [] },
    })
    const input = wrapper.get<HTMLInputElement>('[aria-label="搜索记录"]')
    const content = wrapper.get('.rec-content').element
    content.scrollTop = 120
    await input.setValue('张')
    expect(content.scrollTop).toBe(0)
    await input.trigger('keydown', { key: 'Escape', isComposing: true })
    expect(input.element.value).toBe('张')
    await wrapper.get('[aria-label="清空搜索"]').trigger('click')
    expect(input.element.value).toBe('')
    expect(document.activeElement).toBe(input.element)
    await input.setValue('测试')
    await input.trigger('keydown', { key: 'Escape' })
    expect(input.element.value).toBe('')
  })

  it('工具行与筛选行照常渲染（区间档位、搜索、下拉）', () => {
    wrapper = mount(HistoryPanel, {
      props: { version: 0, config: null, templates: [], partners: [] },
    })
    expect(wrapper.findAll('.range-chip').map((c) => c.text())).toEqual(['今天', '近 7 天', '近 30 天', '全部'])
    expect(wrapper.find('input[placeholder="搜索作者 / 标题 / 所属期刊 / 期刊时间 / 合作代理"]').exists()).toBe(true)
    expect(wrapper.findAll('.fchip')).toHaveLength(3)
    expect(wrapper.find('[aria-label="筛选所属期刊"]').exists()).toBe(true)
    expect(wrapper.find('[aria-label="筛选期刊时间"]').exists()).toBe(true)
  })

  const config = { employee_name: '测试员工', server_url: 'https://example.test' } as ClientConfig
  const props = { version: 0, config, templates: [], partners: [], serverOk: true }
  const row = {
    work_date: '2026-12-20', created_at: '2026-12-20T01:00:00Z', template_name: '期刊',
    author: '陈明', title: '测试标题', partner_name: '', status: 'success', has_image: true,
  }
  const result = {
    ok: true, total: 60, pages: 2, page: 1, size: 50, today: row.work_date, today_count: 10,
    range: 'all', start: '2000-01-01', end: row.work_date,
    items: [
      { ...row, id: 1, image_filename: '第一张.jpg' },
      { ...row, id: 2, status: 'failed', has_image: false, error_message: '请检查图层；错误码 -2147221008' },
      { ...row, id: 3, work_date: '2026-12-19', image_filename: '第二张.jpg' },
    ],
  }

  it('默认表格，摘要区分服务端总数和已加载状态，切换画廊后按日期分组并跳过无图记录', async () => {
    vi.mocked(api.history).mockResolvedValueOnce(result)
    wrapper = mount(HistoryPanel, { props })
    await flushPromises()
    expect(wrapper.findComponent(HistoryTable).exists()).toBe(true)
    expect(wrapper.findAll('.summary-card strong').map(c => c.text())).toEqual(['60', '10', '3', '2'])
    await wrapper.get('[aria-label="图片视图"]').trigger('click')
    expect(wrapper.findAll('.gallery-group')).toHaveLength(2)
    expect(api.history).toHaveBeenCalledTimes(1)
    await wrapper.get('.gallery-image').trigger('click')
    expect(wrapper.get('.lb-index').text()).toBe('1 / 2')
    await wrapper.get('[title="下一张"]').trigger('click')
    expect(wrapper.get('.lb-index').text()).toBe('2 / 2')
    expect(wrapper.get('.lb-caption').text()).toContain('第二张.jpg')
    expect(wrapper.get('.lb-actions').text()).toContain('复制文件名')
  })

  it('历史页不再提供旧版失败投稿筛选', async () => {
    vi.mocked(api.history).mockResolvedValueOnce(result)
    wrapper = mount(HistoryPanel, { props, attachTo: document.body })
    await flushPromises()
    expect(wrapper.find('[aria-label="筛选状态"]').exists()).toBe(false)
    expect(wrapper.text()).not.toContain('失败 · 已加载')
  })

  it('从详情切到图片预览后，关闭预览仍把焦点还给原列表入口', async () => {
    vi.mocked(api.history).mockResolvedValueOnce(result)
    wrapper = mount(HistoryPanel, { props, attachTo: document.body })
    await flushPromises()
    await wrapper.get('[aria-label="图片视图"]').trigger('click')
    const detailButton = wrapper.get('.gallery-foot .link')
    ;(detailButton.element as HTMLElement).focus()
    await detailButton.trigger('click')
    await flushPromises()

    const viewImage = wrapper.findAll('.drawer-actions button').find(button => button.text().includes('查看图片'))
    expect(viewImage).toBeDefined()
    await viewImage!.trigger('click')
    await flushPromises()
    expect(wrapper.find('.lightbox').exists()).toBe(true)

    await wrapper.get('.lb-close').trigger('click')
    await flushPromises()
    expect(wrapper.find('.lightbox').exists()).toBe(false)
    expect(document.activeElement).toBe(detailButton.element)
  })

  it('离线重开仅恢复同一员工和查询的快照，不能从缓存导出，恢复连接后可刷新', async () => {
    vi.mocked(api.history).mockResolvedValueOnce(result)
    wrapper = mount(HistoryPanel, { props })
    await flushPromises()
    wrapper.unmount()
    wrapper = mount(HistoryPanel, { props: { ...props, serverOk: false } })
    await flushPromises()
    expect(wrapper.text()).toContain('本地缓存')
    expect(wrapper.findAll('.rec-row')).toHaveLength(3)
    expect(wrapper.get('.rec-header-actions .ghost').attributes('disabled')).toBeDefined()
    vi.mocked(api.history).mockResolvedValueOnce(result)
    await wrapper.setProps({ serverOk: true })
    await wrapper.get('.rec-header-actions button').trigger('click')
    await flushPromises()
    expect(wrapper.text()).not.toContain('本地缓存')
    wrapper.unmount()
    wrapper = mount(HistoryPanel, { props: { ...props, serverOk: false, config: { ...config, employee_name: '另一员工' } } })
    await flushPromises()
    expect(wrapper.find('.result.warn').exists()).toBe(true)
    expect(wrapper.find('.rec-row').exists()).toBe(false)
  })
})
