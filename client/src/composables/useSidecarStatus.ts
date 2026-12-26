/**
 * sidecar 状态与数据（composable）
 *
 * 配置 / 模板 / 名单 / 队列 / 今日计数的加载与刷新，60 秒轮询（含断线恢复
 * 自动补传）、死信重试。所有数字以 /status 为权威，界面各处只读这里的状态。
 *
 * 补传与"今日数"只有主窗做（ownsQueue），辅助窗只读 /status——三个窗口各跑
 * 一份这个 composable，全都补传就会把同一批积压重复提交（见 utils/windowRole）。
 */

import { computed, onUnmounted, ref, type Ref } from 'vue'
import { api, type ClientConfig, type PsInfo } from '../api/sidecar'
import { useSidecarCatalog } from './useSidecarCatalog'
import { useConfirm } from './useConfirm'
import { useToast } from './useToast'
import { splitErrorText } from '../utils/errorText'
import { ownsQueue } from '../utils/windowRole'

interface SidecarStatusOptions {
  /** 主题以服务端配置为准：refreshStatus 拿到新配置后由这里判「变没变」 */
  theme: Ref<'dark' | 'light' | 'system'>
  applyTheme: (t: 'dark' | 'light' | 'system') => void
  /** 当前窗口的页面（hash 路由）：决定这个窗口要不要补传 */
  route: Ref<string>
  onSynced?: () => void
}

export function useSidecarStatus(opts: SidecarStatusOptions) {
  const { confirm } = useConfirm()
  const { toast } = useToast()

  const cfg = ref<ClientConfig | null>(null)
  const { templates, allTemplates, templateDir, templatesLoaded, partners, templateError, templateWarning,
    refreshTemplates, refreshAllTemplates, refreshDicts } =
    useSidecarCatalog()
  const serverOk = ref(false)
  /** 本机 Photoshop 的自动识别结果（sidecar /status 带下来） */
  const ps = ref<PsInfo | null>(null)
  const comAvailable = ref(false)
  const comError = ref('')
  const origins = ref<{ source: string; count: number }[]>([])
  const pending = ref(0)
  const syncing = ref(false)
  let queueVersion = 0
  let retryConfirming = false
  let retryAt = 0
  let retryDelay = 60_000
  let statusSeq = 0
  let todaySeq = 0
  const deadCount = ref(0)
  /** 积压里因配置受阻（401/403/404）的条数：修好 Key/地址后才会自动补上 */
  const pendingBlocked = ref(0)
  /** 受阻原因原文（服务端返回），悬停提示用 */
  const blockedReason = ref('')
  /**
   * 跑完了却既没进服务器也没进队列的次数（本地磁盘/服务异常）。
   * 正常恒为 0——sidecar 有后台结算 + 启动对账兜底，非 0 说明那两条路也失败了，
   * 员工必须看见，否则等到月底对账才发现少了几条记录。
   */
  const unsynced = ref(0)
  const unsyncedHint =
    '记录尚未保存，请检查磁盘空间和成品保存目录。' +
    '软件会继续重试；一直这样请把「设置 → 高级」里的日志发给管理员。'
  const blockedErr = computed(() => splitErrorText(blockedReason.value))
  const blockedHint = computed(
    () =>
      `${pendingBlocked.value} 条记录因配置问题传不上去（${blockedErr.value.summary || '鉴权或地址错误'}）。` +
      '记录都还在本地，去「设置 → 连接」检查 API Key 和服务器地址，改对后会自动补传。',
  )
  /** 受阻原因原文，给 title 用；没原文时为空串 */
  const blockedDetail = computed(() => blockedErr.value.detail)
  const loadError = ref('')
  /** sidecar 权威的生成中标志（切窗口后仍然准确；录入页实时上报的那个在 App） */
  const serverBusy = ref(false)
  // 记录窗今日生成数（HistoryPanel 回传 / 自己拉，用于托盘气泡）
  const todayCount = ref<number>()
  /** 配置自愈提示只弹一次（每个窗口的进程各一次） */
  let recoveryNotified = false
  let themeApplied = false
  /** 待补报提示同理：只弹一次，别每 60 秒骚扰一遍 */
  let unsyncedNotified = false

  /**
   * @param quiet 静默失败：轮询时不弹大错误条（离线有状态点表达），
   *              只有启动阶段才需要把失败摆到台面上
   */
  async function refreshStatus(quiet = false): Promise<boolean> {
    const seq = ++statusSeq
    const version = queueVersion
    try {
      const s = await api.status()
      if (seq !== statusSeq) return false
      if (!s.config) throw new Error('未能读取本地配置')
      if (cfg.value && (cfg.value.employee_name !== s.config.employee_name || cfg.value.server_url !== s.config.server_url)) {
        retryAt = 0
        retryDelay = 60_000
        unsyncedNotified = false
      }
      origins.value = s.origins ?? []
      cfg.value = s.config
      serverOk.value = s.server_reachable
      comAvailable.value = s.com_available
      comError.value = s.com_error || ''
      ps.value = s.ps ?? null
      if (version === queueVersion) {
        pending.value = s.pending
        deadCount.value = s.dead ?? 0
        pendingBlocked.value = s.pending_blocked ?? 0
        blockedReason.value = s.blocked_reason ?? ''
      }
      unsynced.value = s.unsynced ?? 0
      serverBusy.value = !!s.busy
      loadError.value = ''
      if (unsynced.value > 0 && !unsyncedNotified) {
        unsyncedNotified = true
        toast(`有 ${unsynced.value} 次生成还没同步到服务器，正在自动重试`, 'warning')
      }
      // 配置被自愈过（文件损坏）只提示一次：员工需要知道"Key 可能要重填"，
      // 但每 60 秒弹一遍就是骚扰。进程内只弹一次，重启后由 sidecar 重新给。
      const recovered = (s.config_recovered ?? '').trim()
      if (recovered && !recoveryNotified) {
        recoveryNotified = true
        toast(`${recovered}。请在「设置 → 连接」核对服务器地址和 API Key`, 'warning')
      }
      // 主题以服务端配置为准（换机器/重装不丢偏好）
      const next: 'dark' | 'light' | 'system' = s.config.theme === 'light' || s.config.theme === 'system' ? s.config.theme : 'dark'
      // 初始 ref 是 dark，但 CSS 在配置到达前跟随操作系统。
      if (!themeApplied || next !== opts.theme.value) {
        opts.applyTheme(next)
        themeApplied = true
      }
      return true
    } catch (e) {
      if (!quiet && seq === statusSeq) loadError.value = e instanceof Error ? e.message : '本机服务连接失败'
      return false
    }
  }

  /**
   * sidecar 是 Tauri 启动的子进程，比窗口晚 1~3 秒就绪是常态。
   * 只试一次就报「请重启软件」，员工每次开机都要看一次红条（真实踩坑）。
   */
  async function waitForSidecar(): Promise<boolean> {
    const delays = [0, 400, 800, 1200, 1600, 2000, 2500, 3000]
    for (const d of delays) {
      if (d) await new Promise((r) => setTimeout(r, d))
      if (await refreshStatus(true)) return true
    }
    loadError.value = '本机服务启动失败（与主管服务器无关）'
    return false
  }

  async function syncQueue(mode: 'manual' | 'auto' | 'retry') {
    if (!ownsQueue(opts.route.value) || syncing.value || (retryConfirming && mode !== 'retry')) return
    syncing.value = true
    const owner = cfg.value
    const previousDead = deadCount.value
    try {
      const res = mode === 'retry' ? await api.retryDead() : await api.flushQueue()
      if (cfg.value?.server_url !== owner?.server_url || cfg.value?.employee_name !== owner?.employee_name) return
      if (!res.ok) throw new Error('补传失败')
      // 补传开始前发出的 /status 可能更晚到达，不能把已清空的队列改回去。
      queueVersion++
      pending.value = res.remaining
      deadCount.value = res.dead ?? deadCount.value
      // 受阻条数必须跟着刷新：旧版补传把 401/403 的记录直接删了，界面上
      // "待补传 3 条"变 0 看着像成功；现在记录会留着，必须让员工看见原因
      pendingBlocked.value = res.blocked ?? 0
      blockedReason.value = res.block_reason ?? ''
      if (res.sent > 0) {
        void refreshToday()
        opts.onSynced?.()
      }
      const failed = res.failed ?? 0
      const restored = res.restored ?? 0
      const newDead = Math.max(res.lost || 0, res.dead - previousDead + restored)
      const parts = []
      if (res.sent) parts.push(`已补传 ${res.sent} 条`)
      if (failed) parts.push(`${failed} 条留档无法恢复`)
      if (newDead > 0) parts.push(`${newDead} 条需人工处理`)
      if (res.skipped) parts.push(`跳过 ${res.skipped} 条`)
      if (res.remaining) parts.push(`待上传 ${res.remaining} 条`)
      // 搬回队列却一条都没传出去（服务器仍不可达 / 被受阻条目挡住）时，
      // restored 本身不是坏消息，但必须让员工知道记录还在队列里等下一轮，
      // 否则「重新上传」点完没有任何提示，看起来像按钮失灵。
      const retryStalled = mode === 'retry' && restored > 0 && !res.sent && !res.skipped && !newDead
      if (retryStalled) parts.push(`已搬回 ${restored} 条，本次未能上传，稍后会自动重试`)
      if (failed || newDead > 0 || res.skipped || retryStalled) {
        toast(parts.join('，'), 'warning')
      } else if (res.sent) {
        toast(parts.join('，'), res.remaining ? 'warning' : 'success')
      } else if (mode !== 'auto') {
        if (res.remaining) toast(splitErrorText(res.block_reason).summary || '本次未补传成功，请检查服务器或配置', 'warning')
        else toast('没有待上传的记录', 'info')
      }
    } catch {
      if (mode !== 'auto') toast('补传失败，请检查本地服务或稍后再试', 'error')
    } finally {
      if (pending.value > 0) {
        retryAt = Date.now() + retryDelay
        retryDelay = Math.min(retryDelay * 2, 15 * 60_000)
      } else {
        retryAt = 0
        retryDelay = 60_000
      }
      syncing.value = false
    }
  }

  function flushQueue(manual = false) {
    return syncQueue(manual ? 'manual' : 'auto')
  }

  /** 死信是多次补传仍失败的记录，只有人确认服务端正常了才该重试 */
  async function retryDead() {
    if (syncing.value || retryConfirming || !ownsQueue(opts.route.value)) return
    retryConfirming = true
    try {
      if (!(await confirm({ title: '重新上传', message: `重新尝试上传 ${deadCount.value} 条记录？缺失的图片需要先放回原位置。`, confirmText: '重试' }))) return
      await syncQueue('retry')
    } finally {
      retryConfirming = false
    }
  }

  /**
   * 今日生成数：托盘气泡要显示，但记录窗不常开。
   * 只靠记录窗回传的话，主窗运行时气泡永远是「今日 0」，所以主窗自己也拉一次。
   * 辅助窗不拉：托盘气泡只有主窗在用，跟着打只是白打三次接口。
   */
  async function refreshToday() {
    if (!ownsQueue(opts.route.value)) return
    const seq = ++todaySeq
    try {
      const res = await api.history('today', '', '', 1, 1)
      if (!res.ok || seq !== todaySeq) return
      todayCount.value = res.total
    } catch {
      /* 拉不到就保留上一次的数字，不值得打扰员工 */
    }
  }

  // ==================== 状态轮询 ====================
  let statusTimer: number | undefined
  let pollingStarted = false

  /** 本地服务就绪后才开：服务器恢复后自动补传离线队列，员工不用记着手动点 */
  async function pollStatus() {
      const wasOffline = !serverOk.value
      if (!await refreshStatus(true)) return
      if (templateError.value || templateWarning.value) void refreshTemplates()
      const configBlocked = pendingBlocked.value > 0 && /HTTP (401|403|404)\b/.test(blockedReason.value)
      if (serverOk.value && cfg.value?.server_url?.trim() && pending.value > 0 && !configBlocked && (wasOffline || Date.now() >= retryAt)) {
        void flushQueue()
      }
      // 别的机器/别的窗口可能又生成了，气泡数字跟着走
      refreshToday()
  }
  function startPolling() {
    if (pollingStarted) return
    pollingStarted = true
    statusTimer = window.setInterval(pollStatus, 60_000)
    window.addEventListener('online', pollStatus)
    window.addEventListener('pageshow', pollStatus)
  }

  onUnmounted(() => {
    if (statusTimer !== undefined) window.clearInterval(statusTimer)
    pollingStarted = false
    window.removeEventListener('online', pollStatus)
    window.removeEventListener('pageshow', pollStatus)
  })

  return {
    cfg,
    templates,
    allTemplates,
    templateDir,
    templatesLoaded,
    templateError,
    templateWarning,
    partners,
    serverOk,
    ps,
    comAvailable,
    comError,
    origins,
    pending,
    syncing,
    deadCount,
    pendingBlocked,
    blockedReason,
    blockedHint,
    blockedDetail,
    unsynced,
    unsyncedHint,
    loadError,
    serverBusy,
    todayCount,
    refreshStatus,
    waitForSidecar,
    refreshTemplates,
    refreshAllTemplates,
    refreshDicts,
    flushQueue,
    retryDead,
    refreshToday,
    startPolling,
  }
}
