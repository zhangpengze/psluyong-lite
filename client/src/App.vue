<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import type { ClientConfig } from './api/sidecar'
import {
  broadcastEvent,
  forceQuit,
  hasTauri,
  listenAppEvent,
  listenCloseWhileBusy,
  setGenerating,
  setTrayTooltip,
} from './api/windowCtl'
import { useConfirm } from './composables/useConfirm'
import { useHashRoute } from './composables/useHashRoute'
import { useMainHeight } from './composables/useMainHeight'
import { useSidecarStatus } from './composables/useSidecarStatus'
import { useTheme } from './composables/useTheme'
import { useWindowControls } from './composables/useWindowControls'
import AppHeader from './components/AppHeader.vue'
import RecordForm from './components/RecordForm.vue'
import HistoryPanel from './components/HistoryPanel.vue'
import SettingsPanel from './components/SettingsPanel.vue'
import ToastHost from './components/ToastHost.vue'
import ConfirmDialog from './components/ConfirmDialog.vue'
import { isServerUrlConfigured } from './utils/validate'
import { shouldCloseStatusDetail } from './utils/statusDetail'

const { confirm } = useConfirm()
const statusDetailOpen = ref(false)

// ==================== 三块外壳状态各自成器 ====================
// 路由（hash 分发三窗口）、主题、sidecar 数据、窗口控制、主窗高度自适应
// 都在 composables/ 里，这一层只负责把它们接起来、编排启动流程。
const route = useHashRoute()
const { theme, applyTheme, toggleTheme } = useTheme()

const booting = ref(true)
// 生成成功后让记录面板重新拉一次（同窗口内），跨窗口走 record-added 事件
const historyVersion = ref(0)
// 录用页实时上报的生成中状态
const formBusy = ref(false)

const {
  cfg, templates, templatesLoaded, partners, serverOk, comAvailable, ps,
  pending, deadCount, pendingBlocked, blockedHint, unsynced, unsyncedHint,
  loadError, serverBusy, todayCount,
  refreshStatus, waitForSidecar, refreshTemplates, refreshDicts,
  flushQueue, retryDead, refreshToday, startPolling,
} = useSidecarStatus({ theme, applyTheme, route })

// ==================== 生成中状态（关窗拦截 + 贴边不缩回用）====================
// formBusy：录用页实时上报；serverBusy：sidecar 权威值（切窗口后仍然准确）
const generating = computed(() => formBusy.value || serverBusy.value)
watch(generating, (v) => {
  if (hasTauri()) setGenerating(v).catch(() => {})
})

// 异常全部消失后底栏会隐藏；把展开状态收好，避免下次再出现异常时自动弹开旧详情
watch([pendingBlocked, unsynced, deadCount], ([blocked, unsyncedCount, dead]) => {
  if (shouldCloseStatusDetail(blocked, unsyncedCount, dead)) statusDetailOpen.value = false
})

const {
  hasWindowCtl, pinned, docked, togglePin, toggleDock, openAux,
  applyWindowPrefs, applyWindowConfigDiff, startListeners,
} = useWindowControls({ cfg, route })

useMainHeight({ route, booting })

/** 配置完成度：姓名 / API Key / 服务器地址 三项。
 *  short 是按钮上用的短词（按钮只有 340px 宽，塞不下整句）；
 *  label 是悬停提示里的完整说法。 */
const setupItems = computed(() => [
  { label: '填写你的姓名', short: '姓名', done: !!cfg.value?.employee_name },
  // 服务器地址的默认值是 127.0.0.1（本机调试），对员工等于没配
  { label: '填写服务器地址', short: '服务器地址', done: isServerUrlConfigured(cfg.value?.server_url) },
  { label: '填写 API Key（向主管索取）', short: 'API Key', done: !!cfg.value?.api_key },
])
/** 只列还没做的项，已完成的不占地方；短词印在主按钮上，完整说法挂按钮 title */
const missingItems = computed(() => setupItems.value.filter((i) => !i.done))
/** 首次配置是否配全：以缺项清单为准（含服务器地址）。不能只看姓名+Key——
 * 地址仍是默认回环 127.0.0.1 时，点生成只会发到本机、必然上传失败。 */
const ready = computed(() => setupItems.value.every((i) => i.done))

const deadHint = computed(
  () =>
    `有 ${deadCount.value} 条记录多次补传都没成功，已移到本地 dead 目录留档。` +
    '确认服务器恢复正常后点「重试死信」再试一次。',
)

function onConfigSaved(next: ClientConfig) {
  const prev = cfg.value
  cfg.value = next
  applyTheme(next.theme === 'light' ? 'light' : 'dark')
  refreshTemplates()
  refreshDicts()
  refreshStatus()
  // 窗口类偏好只有主窗能应用：命令在 Rust 里固定操作 main 标签
  applyWindowConfigDiff(prev, next)
  // 其他窗口（记录窗）同步主题与状态
  broadcastEvent('config-changed', { theme: next.theme }).catch(() => {})
}

/** 模板上传/删除后：本窗刷新，并广播让其他窗口（主窗的模板下拉）一起刷新 */
function onTemplatesChanged() {
  refreshTemplates()
  broadcastEvent('config-changed', {}).catch(() => {})
}

function onExported() {
  historyVersion.value += 1
  refreshStatus()
  refreshToday()
  // 记录窗（可能开着）收到后自动刷新，员工不用手动点
  broadcastEvent('record-added', {}).catch(() => {})
}

function onHistoryStats(stats: { total: number; today: number }) {
  todayCount.value = stats.today
}

let started = false

/** 本地服务就绪后才做的事：模板/名单、补传、窗口偏好、轮询、事件 */
async function startAfterReady() {
  // 已经启动过（错误卡片上点了「重试连接」）：监听与轮询都在跑，只缺一次成功的
  // 模板/名单拉取——上一次可能就是它失败的。不重拉的话主窗停在"下拉禁用、
  // 按钮灰"，而且不会再变成「去上传模板」，只能重启软件。
  if (started) {
    await Promise.all([refreshTemplates(), refreshDicts()])
    return
  }
  started = true

  await Promise.all([refreshTemplates(), refreshDicts()])
  flushQueue()
  refreshToday()

  // 窗口三件套：恢复上次的位置/置顶/贴边，再挂贴边回写、位置记忆、自动贴边
  if (cfg.value) applyWindowPrefs(cfg.value)
  startListeners()

  // 生成中关窗拦截：Rust 拦下并通知到这里，确认后才真的退出。
  // 只有主窗执行：关的是主窗，事件却是全局广播，辅助窗跟着弹确认框等于一次关窗弹三个。
  if (route.value === 'main') {
    listenCloseWhileBusy(async () => {
      const ok = await confirm({
        title: '正在生成中',
        message: '录用图还在生成（或等待 PS 响应）。现在关闭会中断本次生成，Photoshop 里可能残留已打开的模板。',
        danger: true,
        confirmText: '仍然退出',
        cancelText: '继续等待',
      })
      if (ok) await forceQuit().catch(() => {})
    })
  }

  // 跨窗口同步：设置窗保存后这里刷新主题；主窗生成完成后记录窗刷新
  listenAppEvent('config-changed', () => {
    refreshStatus(true)
    // 模板与合作伙伴名单也走这个事件：设置窗传了模板/改了名单，
    // 主窗下拉不能等重启才看见
    refreshTemplates()
    refreshDicts()
  })
  listenAppEvent('record-added', () => {
    historyVersion.value += 1
    refreshStatus(true)
  })

  // 状态轮询：服务器恢复后自动补传，气泡数字跟着走
  startPolling()
}

/** 错误卡片上的「重试连接」：重新等 sidecar，成功后再走一遍启动流程 */
async function retryBoot() {
  booting.value = true
  loadError.value = ''
  const ready = await waitForSidecar()
  booting.value = false
  if (ready) await startAfterReady()
}

/** 托盘气泡：在线状态 + 今日进度 + 待补传，不开窗也知道全局 */
// 只有主窗写：「今日数」只有主窗在拉（refreshToday / 记录窗回传），设置窗的
// todayCount 恒为 0，它一开窗就把气泡改成「今日 0」，而且不会自己改回来。
watch([serverOk, pending, todayCount], () => {
  if (!hasTauri() || route.value !== 'main') return
  const state = serverOk.value ? '在线' : '离线'
  const text = `期刊录用助手 · ${state} · 今日 ${todayCount.value} · 待补传 ${pending.value}`
  setTrayTooltip(text).catch(() => {})
})

onMounted(async () => {
  // hash 驱动路由由 useHashRoute 监听；这里只负责启动链路
  booting.value = true
  const ready = await waitForSidecar()
  booting.value = false
  if (!ready) return // 停在错误卡片上，等员工点「重试连接」

  await startAfterReady()
})
</script>

<template>
  <a href="#main" class="skip-link">跳到主内容</a>
  <h1 class="sr-only">期刊录用助手</h1>

  <div class="wallpaper" aria-hidden="true" />

  <div class="app" :data-window="route">
    <!-- 主窗头部：logo + 记录/设置入口 + 窗口控件 + 服务器状态（单行） -->
    <AppHeader
      v-if="route === 'main'"
      :server-ok="serverOk"
      :pinned="pinned"
      :docked="docked"
      :theme="theme"
      :has-window-ctl="hasWindowCtl"
      @open-aux="openAux"
      @toggle-pin="togglePin"
      @toggle-dock="toggleDock"
      @toggle-theme="toggleTheme"
    />

    <main
      id="main"
      class="body"
      :class="{ bare: route !== 'main', 'settings-body': route === 'settings' && !booting && !loadError }"
    >
      <!-- 启动中：虚线圆旋转，比静态圆更像"还活着"；spin keyframes 与搜索刷新共用 -->
      <div v-if="booting" class="empty booting">
        <span class="e-ico">
          <svg viewBox="0 0 16 16" width="18" height="18">
            <circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" stroke-width="1.3" stroke-dasharray="28 12" />
          </svg>
        </span>
        正在启动…
      </div>

      <template v-else>
        <div v-if="loadError" class="result fail">
          <div class="head"><span class="ico">!</span>{{ loadError }}</div>
          <div>本地服务会由客户端自动重启（通常几秒）。点下面按钮再试一次；多次失败请把「设置 → 高级」里的日志发给管理员。</div>
          <button class="btn ghost sm mt-3" @click="retryBoot">重试连接</button>
        </div>

        <!-- 配置没配完时不再单独占一条横幅：那句话搬到主按钮上
             （"还差 2 步：姓名 · API Key"，点它直接去设置）。
             首启引导本来就该长在"现在该做什么"上，而不是常驻一块地方。 -->

        <div v-if="!comAvailable && route === 'main'" class="result warn">
          <div class="head"><span class="ico">!</span>本机缺少 PS 自动化组件</div>
          <div>未检测到 pywin32，无法调用 Photoshop。请安装依赖后重启客户端。</div>
        </div>

        <!-- 装没装 PS 是运行时才知道的事：识别不到就在这儿说一声，
             别等员工点完生成才弹一个看不懂的 COM 错误。
             COM 组件缺失（pywin32）优先报，那条更根本。 -->
        <div v-else-if="ps && !ps.found && route === 'main'" class="result warn">
          <div class="head"><span class="ico">!</span>未识别到本机安装的 Photoshop</div>
          <div>
            自动识别没找到 Photoshop（任意版本、任意盘符都会找）。请先安装，
            或到设置里手动指定路径。
          </div>
          <button class="btn ghost sm mt-3" @click="openAux('settings')">去设置</button>
        </div>

        <RecordForm
          v-if="route === 'main'"
          :config="cfg"
          :templates="templates"
          :templates-loaded="templatesLoaded"
          :partners="partners"
          :ready="ready"
          :missing="missingItems.map((i) => i.short)"
          :missing-detail="missingItems.map((i) => i.label).join('、')"
          @exported="onExported"
          @busy-change="formBusy = $event"
          @need-settings="openAux('settings')"
        />

        <HistoryPanel
          v-else-if="route === 'history'"
          :version="historyVersion"
          :config="cfg"
          :templates="templates"
          :partners="partners"
          @stats="onHistoryStats"
          @open-settings="openAux('settings')"
        />

        <SettingsPanel
          v-else
          :config="cfg"
          :server-ok="serverOk"
          :ps="ps"
          :templates="templates"
          @saved="onConfigSaved"
          @templates-changed="onTemplatesChanged"
        />
      </template>
    </main>

    <!-- 主窗底栏：无事可报时整体隐藏（离线/待补传/死信/待补报才出现），姓名悬停可见 -->
    <footer
      v-if="route === 'main' && (pending > 0 || deadCount > 0 || unsynced > 0 || !serverOk)"
      class="statusbar"
    >
      <span class="me" :title="cfg?.employee_name || ''">{{ cfg?.employee_name || '未设置姓名' }}</span>
      <span v-if="!serverOk" class="status-summary">服务器离线</span>
      <span v-if="pending > 0" class="status-summary">待补传 {{ pending }} 条</span>
      <span v-if="unsynced > 0" class="dead status-summary">待补报 {{ unsynced }} 次</span>
      <span v-if="deadCount > 0" class="dead status-summary">死信 {{ deadCount }} 条</span>
      <!-- 受阻原因较长，默认不挤在底栏；点「详情」展开完整说明与处理入口 -->
      <button
        v-if="pendingBlocked > 0 || unsynced > 0 || deadCount > 0"
        type="button"
        class="status-detail-btn"
        :aria-expanded="statusDetailOpen"
        @click="statusDetailOpen = !statusDetailOpen"
      >{{ statusDetailOpen ? '收起' : '详情' }}</button>
      <div class="spacer" />
      <button v-if="pending > 0" type="button" class="link status-action" @click="flushQueue(true)">立即补传</button>
      <button v-if="deadCount > 0" type="button" class="dead-link status-action" @click="retryDead">重试死信</button>
      <div v-if="statusDetailOpen" class="status-detail">
        <div v-if="pendingBlocked > 0" class="sd-item blocked">
          <b>{{ pendingBlocked }} 条因配置问题无法补传</b>
          <span>{{ blockedHint }}</span>
          <button type="button" class="link" @click="openAux('settings')">去检查账号设置</button>
        </div>
        <div v-if="unsynced > 0" class="sd-item dead">
          <b>{{ unsynced }} 次记录尚未补报</b>
          <span>{{ unsyncedHint }}</span>
        </div>
        <div v-if="deadCount > 0" class="sd-item dead">
          <b>{{ deadCount }} 条已转入本地死信留档</b>
          <span>{{ deadHint }}</span>
        </div>
      </div>
    </footer>
  </div>

  <ToastHost />
  <ConfirmDialog />
</template>
