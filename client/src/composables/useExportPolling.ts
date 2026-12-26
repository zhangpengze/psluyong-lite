import { computed, ref, type Ref } from 'vue'
import { api, type ExportResult } from '../api/sidecar'

export function useExportPolling(recovering: Ref<boolean>, heartbeatStale: Ref<boolean>, disposed: () => boolean) {
  let pollTimer: number | undefined
  let cancelActivePoll: (() => void) | undefined
  const phase = ref('')
  function phaseText(): string {
    if (recovering.value && !phase.value) return '正在核对上次生成结果…'
    switch (phase.value) {
      case 'connect': return '正在连接 Photoshop…'
      case 'open': return '正在打开模板…'
      case 'replace': return '正在替换文字…'
      case 'export': return '正在导出图片…'
      case 'check': return '正在检查成品…'
      case 'settle': return '正在保存记录…'
      case 'complete': return '已完成'
      default: return '正在准备任务…'
    }
  }

  const progressPct = computed(() => ({ connect: 10, open: 25, replace: 45, export: 70, check: 88, settle: 96, complete: 100 }[phase.value as string] ?? 4))

  function stopPolling() {
    if (pollTimer) window.clearTimeout(pollTimer)
    pollTimer = undefined
    cancelActivePoll?.()
    cancelActivePoll = undefined
  }

  /** 轮询连续失败多久才定性：sidecar 抖一下/被监督线程拉起的那一两秒，任务多半还在跑 */
  const POLL_TOLERATE_MS = 10_000

  function poll(id: string): Promise<ExportResult> {
    stopPolling()
    return new Promise((resolve, reject) => {
      let failSince = 0
      let settled = false
      let cancelled = false
      const settle = (fn: () => void) => {
        if (settled) return
        settled = true
        cancelActivePoll = undefined
        fn()
      }
      const cancel = () => {
        if (settled) return
        cancelled = true
        if (pollTimer) window.clearTimeout(pollTimer)
        pollTimer = undefined
        settle(() => reject(new Error('任务轮询已停止')))
      }
      cancelActivePoll = cancel
      const tick = async () => {
        if (cancelled) return
        if (disposed()) return cancel()
        try {
          const s = await api.exportStatus(id)
          if (cancelled) return
          if (disposed()) return cancel()
          if (typeof s.finished !== 'boolean' || (!s.finished && s.state === 'unknown')) {
            throw new Error('任务状态暂时不可用')
          }
          failSince = 0
          if (s.finished) {
            phase.value = s.ok ? 'complete' : 'check'
            settle(() => resolve(s))
          } else {
            phase.value = s.settling ? 'settle' : s.phase || ''
            // 心跳恢复后提示要能消失，不能 once-true 永远挂着
            heartbeatStale.value = 'heartbeat_stale' in s ? !!s.heartbeat_stale : false
            pollTimer = window.setTimeout(tick, 1500)
          }
        } catch (e) {
          if (cancelled) return
          if (disposed()) return cancel()
          // 单次失败不下结论：这一刻判"生成失败"，图可能已经导出来了，
          // 员工重点一次会撞 409（当天重复提交），还白跑一轮 PS。
          if (!failSince) failSince = Date.now()
          if (Date.now() - failSince < POLL_TOLERATE_MS) {
            pollTimer = window.setTimeout(tick, 1500)
            return
          }
          settle(() => reject(
            new Error(
              '无法确认这次生成的结果（本地服务没有响应）。请先到成品保存目录看一眼有没有这张图，再决定是否重新生成',
            ),
          ))
        }
      }
      void tick()
    })
  }

  return { phase, phaseText, progressPct, poll, stopPolling }
}
