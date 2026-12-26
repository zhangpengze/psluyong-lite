import { afterEach, describe, expect, it } from 'vitest'
import { mount, type VueWrapper } from '@vue/test-utils'
import HistoryLightbox from './HistoryLightbox.vue'
import type { HistoryItem } from '../api/sidecar'

const ITEM = {
  id: 1,
  title: '测试记录',
  author: '张三',
  template_name: '教育研究',
  created_at: '2026-01-01T12:00:00Z',
  image_filename: '张三.jpg',
} as HistoryItem

describe('记录大图预览操作', () => {
  let wrapper: VueWrapper | undefined

  afterEach(() => {
    wrapper?.unmount()
    wrapper = undefined
  })

  it('缩放未加载或已到边界时禁用无效按钮', async () => {
    wrapper = mount(HistoryLightbox, {
      props: { item: ITEM, items: [ITEM] },
    })
    const zoomOut = () => wrapper!.get('button[title="缩小"]')
    const zoomIn = () => wrapper!.get('button[title="放大"]')
    expect(zoomOut().attributes('disabled')).toBeDefined()
    expect(zoomIn().attributes('disabled')).toBeDefined()

    await wrapper.get('img').trigger('load')
    expect(zoomOut().attributes('disabled')).toBeDefined()
    expect((zoomIn().element as HTMLButtonElement).disabled).toBe(false)
    await zoomIn().trigger('click')
    expect((zoomOut().element as HTMLButtonElement).disabled).toBe(false)
  })

  it('打开目录期间禁用按钮，防止视觉上可点但请求被忽略', async () => {
    wrapper = mount(HistoryLightbox, {
      props: { item: ITEM, items: [ITEM], openingOutput: true },
    })
    const button = wrapper.get('button[aria-busy="true"]')
    expect(button.text()).toContain('正在打开')
    expect(button.attributes('disabled')).toBeDefined()
    await button.trigger('click')
    expect(wrapper.emitted('open-output')).toBeUndefined()
  })
})
