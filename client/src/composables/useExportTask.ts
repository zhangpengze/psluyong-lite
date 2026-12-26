/**
 * 生成任务生命周期（composable）
 *
 * 一次「生成录用」从提交 → 轮询 worker → 取消 → 结果落定的全过程都在这里：
 * 计时、心跳、90 秒后的取消入口、结果态。表单字段本身留在 RecordForm，
 * 这里只通过 options 读写它们——任务编排与表单录入是两件事。
 *
 * 取消入口的由来：正常生成 5~20 秒；等过 90 秒说明 PS 卡在对话框/大模板/
 * 被占用上，再等下去只是浪费时间。这时候把主按钮换成「取消生成」，
 * 员工才有自救手段——之前没有这个入口，唯一出路是关掉整个软件。
 */

import { computed, onMounted, onUnmounted, ref, watch, type Ref } from 'vue'
import { api, type ClientConfig, type ExportOk, type ExportResult, type TemplateItem } from '../api/sidecar'
import { errorToastText } from '../utils/errorText'
import { useExportPolling } from './useExportPolling'
import { useConfirm } from './useConfirm'
import { useToast } from './useToast'

const CANCEL_AFTER_S = 90

interface ExportTaskOptions {
  /** 表单字段（由 RecordForm 持有）：任务读它们拼请求，成功后按配置清空 */
  templateId: Ref<string>
  templates: () => TemplateItem[]
  author: Ref<string>
  title: Ref<string>
  partner: Ref<string>
  /** 当前配置（auto_clear / last_* 记忆用），异步到的可能还是 null */
  config: () => ClientConfig | null
  /** 提交前的最后一道闸：表单没填全时直接不发请求 */
  canStart: () => boolean
  /** 成功瞬间：通知父组件（emit exported）并清草稿 */
  onExported: (result: ExportResult, snapshot?: ExportResult['snapshot']) => void
  /** 成功落定：结果条滚进可视区（表单已清空，员工一眼看到成品） */
  scrollResult: () => void
  /** busy 解除后聚焦作者框（连续录入）；禁用中的 input 接收不了焦点，必须等解除 */
  focusAuthor: () => void
}

export function useExportTask(opts: ExportTaskOptions) {
  const { toast } = useToast()
  const { confirm } = useConfirm()

  const busy = ref(false)
  const result = ref<ExportResult | null>(null)
  const recovering = ref(false)
  const current = computed(() => ({
    template_id: opts.templateId.value, author: opts.author.value.trim(),
    title: opts.title.value.trim(), partner_name: opts.partner.value.trim(),
    journal_name: opts.templates().find(t => t.id === opts.templateId.value)?.journal ?? '',
  }))
  const submitted = ref<ExportResult['snapshot']>()
  const previous = computed(() => {
    const source = result.value?.snapshot ?? submitted.value
    const draft = current.value
    return !!source && (source.author !== draft.author || source.title !== draft.title ||
      source.template_id !== draft.template_id || source.partner_name !== draft.partner_name ||
      (source.journal_name ?? '') !== draft.journal_name)
  })
  const needsCheck = computed(() => {
    const r = result.value
    if (previous.value || !r) return false
    return r.ok || !!(r.uncertain || (r.unsettled && r.image_path))
  })
  const elapsed = ref(0)
  const heartbeatStale = ref(false)
  const taskId = ref('')
  const cancelling = ref(false)
  let timer: number | undefined
  let disposed = false
  let checking = false
  let confirmingSubmit = false

  async function refreshDelivery() {
    const old = result.value
    const oldSyncing = !!(old?.ok && old.syncing)
    const id = taskId.value
    if (!id || !old || busy.value || checking || disposed) return
    if (!(old.ok ? old.queued || old.dead_lettered || oldSyncing : old.unsettled || old.dead_lettered)) return
    checking = true
    try {
      const next = await api.exportStatus(id)
      if (disposed || old !== result.value || !next.finished || next.task_id !== id) return
      if (next.ok && (!old.ok || oldSyncing || next.uploaded || (!next.queued && old.queued) || (old.dead_lettered && !next.dead_lettered))) {
        result.value = next
        trackTask(pendingKey(), id, next)
        if (next.uploaded) toast('本次记录和图片已同步', 'success')
        else if (oldSyncing && next.queued) toast('图片已保存，服务器暂时无法接收，已加入补传队列', 'warning')
        else if (oldSyncing && next.dead_lettered) toast('图片已保存，但服务器拒绝接收，请查看详情处理', 'error')
      } else if (!next.ok && next.dead_lettered && !old.dead_lettered) result.value = next
    } catch { /* 保留最后一次可确认的结果 */ }
    finally { checking = false }
  }
  watch(result, (r, _, cleanup) => {
    const syncing = !!(r?.ok && r.syncing)
    if (!r || !(r.ok ? r.queued || r.dead_lettered || syncing : r.unsettled || r.dead_lettered)) return
    const interval = window.setInterval(refreshDelivery, syncing ? 2_000 : 15_000)
    cleanup(() => window.clearInterval(interval))
  })

  function pendingKey() {
    const cfg = opts.config()
    return cfg?.employee_name && cfg.server_url
      ? 'psluyong-lite.pending-task:' + JSON.stringify([cfg.server_url, cfg.employee_name])
      : ''
  }

  function trackTask(key: string, id: string, final?: ExportResult) {
    if (!key) return
    try {
      if (!final) localStorage.setItem(key, id)
      else if ((final.ok || !final.unsettled) && localStorage.getItem(key) === id) {
        localStorage.removeItem(key)
      }
    } catch { /* 存储不可用不影响当前生成 */ }
  }

  const cancelVisible = computed(() => busy.value && !!taskId.value && !result.value && elapsed.value >= CANCEL_AFTER_S)
  const canCancel = computed(() => cancelVisible.value && !cancelling.value)

  const { phase, phaseText, progressPct, poll, stopPolling } = useExportPolling(recovering, heartbeatStale, () => disposed)
  function stopTimers() {
    if (timer) window.clearInterval(timer)
    stopPolling()
  }

  async function rememberThisCombo() {
    try {
      await api.saveConfig({
        last_template_id: opts.templateId.value,
        last_partner: opts.partner.value,
      })
    } catch (e) {
      console.warn('记住上次选择的期刊和合作代理失败（不影响本次生成）', e)
    }
  }

  // 重启后只查询原任务，不用当前草稿覆盖上次组合，也不清空新输入。
  onMounted(async () => {
    const key = pendingKey()
    if (!key) return
    let id: string | null
    try { id = localStorage.getItem(key) } catch { return }
    if (!id || !/^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$/.test(id)) return
    busy.value = recovering.value = true
    submitted.value = current.value
    taskId.value = id
    timer = window.setInterval(() => (elapsed.value += 1), 1000)
    try {
      const previous = await poll(id)
      result.value = previous
      trackTask(key, id, previous)
      if (previous.ok) {
        toast('已找回上次生成的成品，请核对后再操作', 'warning')
      }
    } catch (e) {
      result.value = { ok: false, uncertain: true, error: e instanceof Error ? e.message : '无法确认生成结果' }
      trackTask(key, id, result.value)
    } finally {
      stopTimers()
      busy.value = false
      await opts.scrollResult()
      recovering.value = false
    }
  })

  async function submit() {
    if (busy.value || confirmingSubmit || !opts.canStart()) return
    if (needsCheck.value) {
      const generated = result.value && !result.value.ok && result.value.unsettled
      let confirmed = false
      confirmingSubmit = true
      try {
        confirmed = await confirm({
          title: generated || result.value?.ok ? '已有成品，仍要重新生成？' : '已核对成品保存目录？',
          message: result.value?.ok ? '上次生成已完成。请先核对成品，避免重复生成同一篇稿件。'
            : generated ? '图片已生成，记录待保存。重新生成不能修复记录，请先核对本机成品。'
            : '上一次可能已经出图。确认没有可用成品后再生成，以免重复。',
          confirmText: '确认重新生成',
          cancelText: '返回核对',
        })
      } finally {
        confirmingSubmit = false
      }
      if (!confirmed || busy.value || !opts.canStart()) return
    }

    busy.value = true
    const owner = opts.config()?.employee_name
    const server = opts.config()?.server_url
    const key = pendingKey()
    phase.value = ''
    result.value = null
    elapsed.value = 0
    heartbeatStale.value = false
    taskId.value = ''
    // 生成通常 5-20 秒，给个跳动的秒数，员工不会以为卡死
    timer = window.setInterval(() => (elapsed.value += 1), 1000)

    try {
      submitted.value = current.value
      const start = await api.exportImage({ ...current.value, employee_name: owner, server_url: server,
        output_dir: opts.config()?.output_dir })
      if (!start.ok) {
        // 409 busy：上一次还没结束，明确告诉员工现状
        result.value = { ok: false, error: start.error || '生成请求失败，请稍后重试' }
        return
      }
      taskId.value = start.task_id
      trackTask(key, start.task_id)
      if (disposed) return

      // 轮询 worker 子进程：setTimeout 链式调度，上一次没回来绝不叠加请求
      const finalRes = await poll(start.task_id)
      trackTask(key, start.task_id, finalRes)
      result.value = finalRes

      if (finalRes.ok) {
        // 记住组合只是下一次录入的便利项，不能拖住已经完成的任务和清空表单。
        if (opts.config()?.employee_name === owner && opts.config()?.server_url === server) void rememberThisCombo()
        if (opts.config()?.auto_clear) {
          opts.author.value = ''
          opts.title.value = ''
        }
        // snapshot 在 auto_clear 清空输入前保留，给屏幕中央提示窗显示作者姓名。
        opts.onExported(finalRes, submitted.value)
        // 如实反映上传结局：不能把"进了死信/没入队"也说成"联网后自动补传"——
        // 那两种一条都不会补，员工以为数据安全，其实丢了。sidecar 已经把这些
        // 说清楚（uploaded/queued/dead_lettered/duplicate/upload_message），照抄即可。
        const ok = finalRes as ExportOk
        const synced = ok.uploaded
        const msg = ok.duplicate && !synced
          ? '服务器已有这条记录，本次未替换服务器图片，请核对本机成品'
          : synced
            ? '生成成功，已同步到服务器'
          : ok.dead_lettered
            ? ok.upload_message ||
              '已生成，上传失败，已在本地留档。请查看详情处理。'
            : ok.queued
              ? ok.upload_message || '生成成功，已存本地（联网后自动补传）'
              : // 既没同步、也没入队（如超限未入队）：如实说明，绝不谎称会自动补传
                ok.upload_message || '生成成功，但未同步到服务器，也不会自动补传；请联系主管处理'
        const kind: 'success' | 'warning' | 'error' = synced ? 'success' : ok.dead_lettered ? 'error' : 'warning'
        toast(msg, kind)
        await opts.scrollResult()
      } else if (finalRes.cancelled) {
        toast('已取消生成', 'warning')
      }
    } catch (e) {
      result.value = { ok: false, uncertain: true, error: e instanceof Error ? e.message : '无法确认生成结果' }
    } finally {
      stopTimers()
      busy.value = false
      if (result.value?.ok && opts.config()?.auto_clear) opts.focusAuthor()
    }
  }

  /** 取消生成：只有等过 CANCEL_AFTER_S 才给这个入口，避免误触 */
  async function cancel() {
    if (!canCancel.value || !taskId.value) return
    const id = taskId.value
    cancelling.value = true
    try {
      const ok = await confirm({
        title: '取消这次生成',
        message:
          '这次生成会被中断，已经跑掉的时间不会回来。Photoshop 里可能留下这个模板的未保存文档，重试前记得手动关掉。',
        danger: true,
        confirmText: '取消生成',
        cancelText: '继续等待',
      })
      if (!ok || !cancelVisible.value || taskId.value !== id) return
      const res = await api.cancelExport(id)
      // 成功时不用提示：轮询马上会拿到 cancelled 终态，那里统一提示一次，
      // 两个地方都弹会看到两条 toast
      if (!res.ok) toast(errorToastText(res.error || '取消请求没有送达，请稍后再试'), 'error')
    } catch (e) {
      toast(errorToastText(e instanceof Error ? e.message : '取消请求没有送达，请稍后再试'), 'error')
    } finally {
      cancelling.value = false
    }
  }

  /** 手动重填：收起结果条（任务态归零交给下一次 submit） */
  function retry() {
    result.value = null
  }

  onUnmounted(() => {
    disposed = true
    stopTimers()
  })

  return {
    busy,
    recovering,
    needsCheck,
    previous,
    refreshDelivery,
    result,
    elapsed,
    heartbeatStale,
    cancelling,
    cancelVisible,
    canCancel,
    progressPct,
    phaseText,
    submit,
    cancel,
    retry,
  }
}
