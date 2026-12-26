/**
 * 生成任务：成功之后"记住这次组合"失败，不能把结论翻成失败。
 *
 * 现场是这样的：图已经导出到输出目录、记录也已经上报，只剩"把上次用的模板/
 * 合作代理记下来"这一步。它在主 try 里，saveConfig 一抛（磁盘满、文件被占用、
 * 配置被别处改坏）→ catch 把 result 改成失败 → 员工看到"生成失败"必然再点
 * 一次 → 撞 409（当天重复提交）→ 白跑一轮 Photoshop，还多一条 failed
 * 污染失败率。整条链的起点只是一个"顺手记一下"。
 */

import { beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { makeOpts, mocks, mountTask, okResult } from './exportTaskFixture'

describe('useExportTask · 记住上次组合失败不算生成失败', () => {
  beforeEach(() => {
    mocks.exportImage.mockReset()
    mocks.exportStatus.mockReset()
    mocks.saveConfig.mockReset()
    mocks.toast.mockReset()
    mocks.confirm.mockReset()
    mocks.confirm.mockResolvedValue(true)
    mocks.cancelExport.mockReset()
    mocks.exportImage.mockResolvedValue({ ok: true, task_id: 'task-1', state: 'started' })
    mocks.exportStatus.mockResolvedValue(okResult())
    mocks.saveConfig.mockResolvedValue({ ok: true, config: {} })
  })

  it('已出图但记录待保存：保留草稿，取消确认不会再次启动，重开只查原任务', async () => {
    const config = () => ({ employee_name: '张三', server_url: 'https://example.org', auto_clear: true })
    const { opts, author } = makeOpts({ config })
    mocks.exportStatus.mockResolvedValueOnce({
      ok: false, finished: true, unsettled: true, image_path: 'D:/李四.jpg', error: '待补存',
    })
    const task = mountTask(opts)
    await task.submit()
    expect(task.needsCheck.value).toBe(true)
    expect(author.value).toBe('李四')
    mocks.confirm.mockResolvedValueOnce(false)
    await task.submit()
    expect(mocks.exportImage).toHaveBeenCalledTimes(1)
    mountTask(makeOpts({ config: () => ({ ...config(), employee_name: '其他员工' }) }).opts)
    expect(mocks.exportStatus).toHaveBeenCalledTimes(1)
    const next = makeOpts({ config })
    next.author.value = '新草稿'
    const recovered = mountTask(next.opts)
    await flushPromises()
    expect(mocks.exportStatus).toHaveBeenCalledTimes(2)
    expect(mocks.exportStatus).toHaveBeenLastCalledWith('task-1')
    expect(recovered.result.value?.ok).toBe(true)
    expect(recovered.needsCheck.value).toBe(true)
    expect(next.author.value).toBe('新草稿')
    expect(next.opts.onExported).not.toHaveBeenCalled()
    expect(mocks.exportImage).toHaveBeenCalledTimes(1)
    mountTask(makeOpts({ config }).opts)
    expect(mocks.exportStatus).toHaveBeenCalledTimes(2)
  })

  it('重新生成确认框尚未返回时连点不会弹出第二次或重复提交', async () => {
    const { opts } = makeOpts({ config: () => ({ auto_clear: false }) })
    const task = mountTask(opts)
    await task.submit()
    expect(mocks.exportImage).toHaveBeenCalledTimes(1)

    let resolveConfirm!: (value: boolean) => void
    mocks.confirm.mockImplementationOnce(() => new Promise<boolean>((resolve) => { resolveConfirm = resolve }))
    const first = task.submit()
    const second = task.submit()

    expect(mocks.confirm).toHaveBeenCalledTimes(1)
    resolveConfirm(true)
    await Promise.all([first, second])
    expect(mocks.exportImage).toHaveBeenCalledTimes(2)
  })

  it('切换稿件不触发重复确认，回到原稿仍需核对，补传回执只更新原任务', async () => {
    const { opts, title } = makeOpts({ config: () => ({ auto_clear: false }) })
    const task = mountTask(opts)
    mocks.exportStatus.mockResolvedValueOnce(okResult({ queued: true, uploaded: false }))
    await task.submit()
    const original = title.value
    expect(task.needsCheck.value).toBe(true)
    title.value = '另一篇'
    expect(task.previous.value).toBe(true)
    expect(task.needsCheck.value).toBe(false)
    mocks.exportStatus.mockResolvedValueOnce(okResult({ task_id: 'other' }))
    await task.refreshDelivery()
    expect(task.result.value).toMatchObject({ queued: true })
    await task.refreshDelivery()
    expect(task.result.value).toMatchObject({ uploaded: true, queued: false })
    title.value = original
    expect(task.needsCheck.value).toBe(true)
  })

  it('saveConfig 抛异常时，结果仍然是成功', async () => {
    mocks.saveConfig.mockRejectedValue(new Error('配置写入失败：磁盘已满'))
    const { opts } = makeOpts()
    const task = mountTask(opts)

    await task.submit()

    expect(task.result.value?.ok).toBe(true)
  })

  it('保存上次组合尚未返回时不拖住生成成功和连续录入', async () => {
    let finish!: (value: { ok: true; config: Record<string, never> }) => void
    mocks.saveConfig.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
    const { opts, author, title } = makeOpts()
    const task = mountTask(opts)

    await task.submit()

    expect(task.busy.value).toBe(false)
    expect(task.result.value?.ok).toBe(true)
    expect(opts.onExported).toHaveBeenCalledTimes(1)
    expect(author.value).toBe('')
    expect(title.value).toBe('')
    finish({ ok: true, config: {} })
  })

  it('saveConfig 抛异常时，照样提示「生成成功」', async () => {
    mocks.saveConfig.mockRejectedValue(new Error('磁盘已满'))
    const { opts } = makeOpts()
    const task = mountTask(opts)

    await task.submit()

    const texts = mocks.toast.mock.calls.map((c) => String(c[0]))
    expect(texts.some((t) => t.includes('生成成功'))).toBe(true)
    expect(texts.some((t) => t.includes('失败'))).toBe(false)
  })

  it('saveConfig 抛异常时，表单仍按 auto_clear 清空（连续录入不能被打断）', async () => {
    mocks.saveConfig.mockRejectedValue(new Error('磁盘已满'))
    const { opts, author, title } = makeOpts()
    const task = mountTask(opts)

    await task.submit()

    expect(author.value).toBe('')
    expect(title.value).toBe('')
  })

  it('saveConfig 抛异常时，父组件的「已导出」通知仍然发出', async () => {
    mocks.saveConfig.mockRejectedValue(new Error('磁盘已满'))
    const { opts } = makeOpts()
    const task = mountTask(opts)

    await task.submit()

    expect(opts.onExported).toHaveBeenCalled()
  })

  it('记住模板和代理，不恢复已清空的作者', async () => {
    const { opts } = makeOpts()
    const task = mountTask(opts)

    await task.submit()

    expect(mocks.saveConfig).toHaveBeenCalledWith({
      last_template_id: 'tpl-1',
      last_partner: '华东出版社',
    })
  })

  it('生成失败时根本不该去写配置', async () => {
    mocks.exportStatus.mockResolvedValue({
      ok: false,
      finished: true,
      task_id: 'task-1',
      error: '模板里找不到占位符',
    })
    const { opts } = makeOpts()
    const task = mountTask(opts)

    await task.submit()

    expect(task.result.value?.ok).toBe(false)
    expect(mocks.saveConfig).not.toHaveBeenCalled()
  })

  it('员工取消时也不写配置', async () => {
    mocks.exportStatus.mockResolvedValue({
      ok: false,
      finished: true,
      task_id: 'task-1',
      error: '已取消',
      cancelled: true,
    })
    const { opts } = makeOpts()
    const task = mountTask(opts)

    await task.submit()

    expect(mocks.saveConfig).not.toHaveBeenCalled()
  })
})

describe('useExportTask · 上传结局如实提示（不再一律说"自动补传"）', () => {
  beforeEach(() => {
    mocks.exportImage.mockReset()
    mocks.exportStatus.mockReset()
    mocks.saveConfig.mockReset()
    mocks.toast.mockReset()
    mocks.confirm.mockReset()
    mocks.confirm.mockResolvedValue(true)
    mocks.cancelExport.mockReset()
    mocks.exportImage.mockResolvedValue({ ok: true, task_id: 'task-1', state: 'started' })
    mocks.saveConfig.mockResolvedValue({ ok: true, config: {} })
  })

  async function runOnce(over: Record<string, unknown>): Promise<[string, string]> {
    mocks.exportStatus.mockResolvedValue(okResult(over))
    const { opts } = makeOpts()
    const task = mountTask(opts)
    await task.submit()
    const calls = mocks.toast.mock.calls
    return calls[calls.length - 1] as [string, string]
  }

  it('死信（413/超限）：明说不会再自动补传，且用 error 级', async () => {
    const [msg, kind] = await runOnce({ uploaded: false, queued: false, dead_lettered: true })
    expect(kind).toBe('error')
    expect(msg).toContain('本地留档')
    expect(msg).not.toContain('联网后自动补传')
  })

  it('进离线队列：提示联网后自动补传，warning 级', async () => {
    const [msg, kind] = await runOnce({ uploaded: false, queued: true })
    expect(kind).toBe('warning')
    expect(msg).toContain('自动补传')
  })

  it('已有记录不表示新图已上传', async () => {
    const [msg, kind] = await runOnce({ uploaded: false, duplicate: true })
    expect(kind).toBe('warning')
    expect(msg).toContain('未替换')
    expect(msg).toContain('已有这条记录')
  })

  it('既没上传也没入队：如实说不会自动补传', async () => {
    const [msg, kind] = await runOnce({ uploaded: false, queued: false })
    expect(kind).toBe('warning')
    expect(msg).toContain('不会自动补传')
  })
})
