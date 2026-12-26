import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { makeOpts, mocks, mountTask, okResult } from './exportTaskFixture'
import { useExportPolling } from './useExportPolling'

describe('useExportTask · 轮询失败不立即定性', () => {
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
    vi.useFakeTimers()
  })

  /** 让 submit 走到第一次轮询、并把失败后的重试定时器挂上 */
  async function settleMicrotasks() {
    for (let i = 0; i < 5; i++) await Promise.resolve()
  }

  it.each(['终态未知', '服务失联'])('重启核对后不会反复恢复失效任务 %s', async reason => {
    const config = () => ({ employee_name: '甲', server_url: 'https://example.org' })
    const key = 'psluyong-lite.pending-task:' + JSON.stringify([config().server_url, config().employee_name])
    localStorage.setItem(key, 'old-task')
    if (reason === '服务失联') mocks.exportStatus.mockRejectedValue(new Error('断连'))
    else mocks.exportStatus.mockResolvedValue({ ok: false, finished: true, uncertain: true, task_id: 'old-task' })
    const task = mountTask(makeOpts({ config }).opts)
    await vi.advanceTimersByTimeAsync(12_000)
    expect(task.needsCheck.value).toBe(true)
    expect(localStorage.getItem(key)).toBeNull()
    mocks.exportStatus.mockClear()
    mountTask(makeOpts({ config }).opts)
    expect(mocks.exportStatus).not.toHaveBeenCalled()
    vi.useRealTimers()
  })

  it('状态查询失败一次后恢复：结果仍按真实终态算，不会判成生成失败', async () => {
    mocks.exportStatus.mockRejectedValueOnce(new Error('本地服务正在重启'))
    mocks.exportStatus.mockResolvedValue(okResult())
    const { opts } = makeOpts()
    const task = mountTask(opts)

    const done = task.submit()
    await settleMicrotasks()
    expect(mocks.exportStatus).toHaveBeenCalledTimes(1)
    // 15 秒过去了：容错窗口内一直在重试，没有提前落结论
    await vi.advanceTimersByTimeAsync(15_000)
    await done

    expect(task.result.value?.ok).toBe(true)
    expect(mocks.exportStatus).toHaveBeenCalledTimes(2)
    vi.useRealTimers()
  })

  it('两次独立的短暂断连不能累计成超时', async () => {
    mocks.exportStatus.mockRejectedValueOnce(new Error('断连'))
    for (let i = 0; i < 7; i++) mocks.exportStatus.mockResolvedValueOnce({ finished: false })
    mocks.exportStatus.mockRejectedValueOnce(new Error('再次断连')).mockResolvedValue(okResult())
    const task = mountTask(makeOpts().opts)
    const done = task.submit()
    await vi.advanceTimersByTimeAsync(16_000)
    await done
    expect(task.result.value?.ok).toBe(true)
    vi.useRealTimers()
  })

  it('等待一分钟仍在连接 PS 时不虚报导出阶段', async () => {
    mocks.exportStatus.mockResolvedValue({ finished: false, phase: 'connect' })
    const task = mountTask(makeOpts().opts)
    const done = task.submit()
    await vi.advanceTimersByTimeAsync(60_000)
    expect(task.phaseText()).toBe('正在连接 Photoshop…')
    mocks.exportStatus.mockResolvedValue(okResult())
    await vi.advanceTimersByTimeAsync(2000)
    await done
    vi.useRealTimers()
  })

  it('等待取消确认期间任务完成，不再发取消请求', async () => {
    let accept!: (value: boolean) => void
    mocks.confirm.mockImplementationOnce(() => new Promise<boolean>(resolve => { accept = resolve }))
    mocks.exportStatus.mockResolvedValue({ finished: false })
    const task = mountTask(makeOpts().opts)
    const done = task.submit()
    await vi.advanceTimersByTimeAsync(91_000)
    const cancel = task.cancel()
    mocks.exportStatus.mockResolvedValue(okResult())
    await vi.advanceTimersByTimeAsync(2000)
    await done
    accept(true)
    await cancel
    expect(mocks.cancelExport).not.toHaveBeenCalled()
    vi.useRealTimers()
  })

  it('连续点击取消只弹一次确认框并只发送一次取消请求', async () => {
    let accept!: (value: boolean) => void
    mocks.confirm.mockImplementationOnce(() => new Promise<boolean>(resolve => { accept = resolve }))
    mocks.exportStatus.mockResolvedValue({ finished: false })
    mocks.cancelExport.mockResolvedValue({ ok: true })
    const task = mountTask(makeOpts().opts)
    const done = task.submit()
    await vi.advanceTimersByTimeAsync(91_000)

    const first = task.cancel()
    const second = task.cancel()
    expect(task.cancelling.value).toBe(true)
    expect(mocks.confirm).toHaveBeenCalledTimes(1)

    accept(true)
    await vi.advanceTimersByTimeAsync(0)
    expect(mocks.cancelExport).toHaveBeenCalledTimes(1)
    mocks.exportStatus.mockResolvedValue({ ok: false, finished: true, task_id: 'task-1', cancelled: true })
    await Promise.all([first, second])
    await vi.advanceTimersByTimeAsync(2_000)
    await done
    vi.useRealTimers()
  })

  it('连续失败超过容错才定性，文案是「结果未知、去成品保存目录确认」而不是「生成失败」', async () => {
    mocks.exportStatus.mockRejectedValue(new Error('Failed to fetch'))
    const { opts } = makeOpts()
    const task = mountTask(opts)

    const done = task.submit()
    await settleMicrotasks()
    await vi.advanceTimersByTimeAsync(9_000)
    // 9 秒还没到 10 秒容错：仍在等，不落结论
    expect(task.result.value).toBeNull()
    expect(task.busy.value).toBe(true)

    await vi.advanceTimersByTimeAsync(3_000)
    await done
    const res = task.result.value
    expect(res?.ok).toBe(false)
    if (!res || res.ok) throw new Error('应当落成失败结果')
    expect(res.error).toContain('成品保存目录')
    expect(res.error).not.toContain('生成失败')
    // 图可能已经出了：绝不能去写"上次组合"，也不能提示成功
    expect(mocks.saveConfig).not.toHaveBeenCalled()
    expect(mocks.toast).not.toHaveBeenCalled()
    vi.useRealTimers()
  })

  it('停止轮询会让仍等待服务响应的 Promise 结束，避免销毁后任务永久悬挂', async () => {
    mocks.exportStatus.mockImplementationOnce(() => new Promise(() => {}))
    const polling = useExportPolling(ref(false), ref(false), () => false)
    const pending = polling.poll('task-1')
    const rejected = expect(pending).rejects.toThrow('任务轮询已停止')

    polling.stopPolling()

    await rejected
  })
})
