import { afterEach, describe, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import RecordTaskStatus from './RecordTaskStatus.vue'
import { api } from '../api/sidecar'

describe('RecordTaskStatus 失败结果', () => {
  afterEach(() => vi.restoreAllMocks())

  it('行内只给中文摘要，长错误可展开全文，并提供复制错误入口', async () => {
    const error = 'Photoshop 自动化调用失败：模板文件被占用，请关闭 PS 后重试。详细错误码 -2147221008'
    const wrapper = mount(RecordTaskStatus, {
      props: {
        busy: false,
        heartbeatStale: false,
        cancelVisible: false,
        result: { ok: false, error },
        config: null,
      },
    })

    // 单行位置只放摘要：错误码不进这一行，原文挂在 title 上
    expect(wrapper.find('.rb-msg').text()).toBe('Photoshop 自动化调用失败：模板文件被占用，请关闭 PS 后重试')
    expect(wrapper.find('.rb-msg').attributes('title')).toBe(error)

    await wrapper.get('.rb-detail-toggle').trigger('click')
    // 展开区必须是原文，一个字不改（员工要原样复制给主管）
    expect(wrapper.find('.rb-error-full').text()).toBe(error)
    expect(wrapper.find('.rb-error-label').text()).toContain('原始错误')
    expect(wrapper.find('.rb-copy-error').exists()).toBe(true)
  })

  it('打开成品文件夹请求未返回时连续点击只触发一次', async () => {
    let finish!: (value: { ok: boolean }) => void
    const open = vi.spyOn(api, 'openFolder').mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const wrapper = mount(RecordTaskStatus, {
      props: {
        busy: false,
        heartbeatStale: false,
        cancelVisible: false,
        result: {
          ok: true, task_id: 'task-1', image_path: 'D:/期刊投稿/张三.jpg', image_name: '张三.jpg',
          warnings: [], duration_ms: 1000, uploaded: true, queued: false, upload_message: '', record_id: 1,
        },
        config: null,
      },
    })
    const button = wrapper.get<HTMLButtonElement>('[aria-label="打开成品文件夹"]')
    button.element.click()
    button.element.click()
    await flushPromises()

    expect(open).toHaveBeenCalledTimes(1)
    expect(button.element.disabled).toBe(true)
    finish({ ok: true })
    await flushPromises()
    expect(button.element.disabled).toBe(false)
  })
})
