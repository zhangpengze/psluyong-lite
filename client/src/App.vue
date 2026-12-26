<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import type { ClientConfig } from './api/sidecar'
import { isServerUrlConfigured } from './utils/validate'
import {
  broadcastEvent,
  forceQuit,
  hasTauri,
  listenAppEvent,
  listenCloseWhileBusy,
  setGenerating,
  setTrayTooltip,
  showSuccessNotice,
} from './api/windowCtl'
import { useConfirm } from './composables/useConfirm'
import { useToast } from './composables/useToast'
import { useHashRoute } from './composables/useHashRoute'
import { useMainHeight } from './composables/useMainHeight'
import { useMainMode } from './composables/useMainMode'
import { useSidecarStatus } from './composables/useSidecarStatus'
import { useTheme } from './composables/useTheme'
import { useWindowControls } from './composables/useWindowControls'
import AppHeader from './components/AppHeader.vue'
import RecordForm from './components/RecordForm.vue'
import HistoryPanel from './components/HistoryPanel.vue'
import SettingsPanel from './components/SettingsPanel.vue'
import ToastHost from './components/ToastHost.vue'
import ConfirmDialog from './components/ConfirmDialog.vue'
import { useSetupChecklist } from './composables/useSetupChecklist'
import SyncStatus from './components/SyncStatus.vue'
import StartupAlerts from './components/StartupAlerts.vue'
import SuccessNotice from './components/SuccessNotice.vue'
import { PRODUCT_NAME } from './constants'

const { confirm } = useConfirm()
const { toast } = useToast()
const mainContent = ref<HTMLElement | null>(null)
const recordForm = ref<InstanceType<typeof RecordForm> | null>(null)

function openSettings(tab: 'account' | 'templates' | 'advanced' | 'wizard') {
  try { localStorage.setItem('psluyong-lite.open-tab', tab) } catch { /* 使用默认分组 */ }
  void openAux('settings')
}

const route = useHashRoute()
const { theme, preference, themeSaving, applyTheme, toggleTheme } = useTheme()

const booting = ref(true)
const historyVersion = ref(0)
const historyIdentity = ref(0)
const formBusy = ref(false)
const draftOwner = ref('')

const {
  cfg, templates, allTemplates, templateDir, templatesLoaded, templateError, templateWarning, partners, serverOk, comAvailable, comError, ps,
  origins, pending, syncing, deadCount, pendingBlocked, blockedHint, blockedDetail, unsynced, unsyncedHint,
  loadError, serverBusy, todayCount,
  refreshStatus, waitForSidecar, refreshTemplates, refreshAllTemplates, refreshDicts,
  flushQueue, retryDead, refreshToday, startPolling,
} = useSidecarStatus({
  theme: preference,
  applyTheme: (next) => { if (!themeSaving.value) applyTheme(next) },
  route,
  onSynced: () => { void broadcastEvent('record-added', {}).catch(() => {}) },
})
// 切换员工时重建表单，但不能卸载一个仍在轮询的生成任务。
watch([cfg, formBusy], ([current, busy]) => {
  if (current && !busy) draftOwner.value = JSON.stringify([current.server_url, current.employee_name])
})

watch(cfg, (next, prev) => {
  if (prev && next && route.value === 'main') applyWindowConfigDiff(prev, next)
})

watch([() => cfg.value?.employee_name, () => cfg.value?.server_url, () => cfg.value?.api_key],
  ([name, url, key], [oldName, oldUrl, oldKey]) => {
    if (oldName === undefined) return
    historyIdentity.value++
    historyVersion.value++
    if (name !== oldName || url !== oldUrl) todayCount.value = undefined
    void refreshToday()
    if (pendingBlocked.value && (url !== oldUrl || key !== oldKey)) void flushQueue()
  })

// ==================== 生成中状态（关窗拦截 + 贴边不缩回用）====================
// formBusy：投稿页实时上报；serverBusy：sidecar 权威值（切窗口后仍然准确）
const generating = computed(() => formBusy.value || serverBusy.value)
let generatingSync = Promise.resolve()
watch(generating, (v) => {
  if (route.value !== 'main' || !hasTauri()) return
  generatingSync = generatingSync.catch(() => {}).then(async () => {
    try {
      await setGenerating(v)
    } catch {
      toast('无法同步生成状态，关闭窗口前请先确认任务已结束', 'warning')
    }
  })
}, { flush: 'sync' })

const {
  hasWindowCtl, pinned, docked, pinBusy, dockBusy, historyOpening, settingsOpening,
  togglePin, toggleDock, openAux,
  applyWindowPrefs, applyWindowConfigDiff, startListeners,
} = useWindowControls({ cfg, route })

const { mode, progress, switchMode, expand, restoreMode, autoFold, cancelFold } = useMainMode(route, booting, docked)
useMainHeight({ route, booting, mode })

async function toggleMainTheme() {
  if (!await toggleTheme() || !cfg.value) return
  // 头部切换不走设置表单；同步本窗快照，避免设置页拿旧主题判断 dirty。
  cfg.value = { ...cfg.value, theme: preference.value }
}

const { missingItems, ready } = useSetupChecklist(cfg)
function offerSetup() {
  if (route.value !== 'main') return
  // 完成/跳过标记落盘在 config.json：换窗口、清缓存、配置自愈都不会再弹
  if (cfg.value?.setup_wizard_done) return
  openSettings('wizard')
}

function onConfigSaved(next: ClientConfig) {
  cfg.value = next
  const preference: 'dark' | 'light' | 'system' = next.theme === 'light' || next.theme === 'system' ? next.theme : 'dark'
  applyTheme(preference)
  refreshTemplates()
  refreshDicts()
  refreshStatus()

  // 其他窗口（记录窗）同步主题与状态
  broadcastEvent('config-changed', { theme: next.theme }).catch(() => {})
}

/** 模板上传/删除后：本窗刷新，并广播让其他窗口（主窗的模板下拉）一起刷新 */
function onTemplatesChanged() {
  refreshTemplates()
  refreshAllTemplates()
  broadcastEvent('config-changed', {}).catch(() => {})
}

function onPresetsChanged(names: string[]) {
  if (cfg.value) cfg.value = { ...cfg.value, journal_presets: names }
  broadcastEvent('config-changed', {}).catch(() => {})
}

function onPartnersChanged(names: string[]) {
  partners.value = names
  if (cfg.value) cfg.value = { ...cfg.value, partners: names }
  broadcastEvent('config-changed', {}).catch(() => {})
}

function onExported(result: import('./api/sidecar').ExportResult, snapshot?: import('./api/sidecar').ExportResult['snapshot'], source: 'generated' | 'delivery' = 'generated') {
  historyVersion.value += 1
  refreshStatus()
  refreshToday()
  // 记录窗（可能开着）收到后自动刷新，员工不用手动点
  broadcastEvent('record-added', {}).catch(() => {})

  // 补传状态更新只刷新记录和计数，不再弹一遍普通的生成成功窗口。
  if (source === 'delivery' || route.value !== 'main' || !result.ok) return
  const kind = result.local_complete
    ? 'saved'
    : result.uploaded
    ? 'synced'
    : result.duplicate
      ? 'duplicate'
      : result.dead_lettered
        ? 'dead'
        : result.queued
          ? 'queued'
          : 'unsynced'
  const name = snapshot?.author || result.snapshot?.author || cfg.value?.employee_name || '投稿人'
  if (cfg.value?.notice_enabled !== false) {
    showSuccessNotice(name, kind, cfg.value?.notice_duration_ms ?? 3800, cfg.value?.notice_position ?? 'center')
      .catch(() => toast('生成已完成，但结果提示窗未能打开', 'warning'))
  }
}

let started = false
let bootingRequest = false

/** 本地服务就绪后才做的事：模板/名单、补传、窗口偏好、轮询、事件 */
async function startAfterReady() {
  if (started) {
    await Promise.all([refreshTemplates(), refreshDicts()])
    return
  }
  started = true

  await Promise.all([refreshTemplates(), refreshDicts()])
  flushQueue()
  refreshToday()

  if (route.value === 'main') await restoreMode()
  if (cfg.value) await applyWindowPrefs(cfg.value)
  startListeners()

  if (route.value === 'main') {
    let refillHandling: Promise<void> = Promise.resolve()
    listenAppEvent('refill-record', (detail) => {
      refillHandling = refillHandling.catch(() => {}).then(async () => {
        if (docked.value) await toggleDock()
        await expand()
        window.dispatchEvent(new CustomEvent('refill-record', { detail }))
      })
    })
    listenCloseWhileBusy(async () => {
      const ok = await confirm({
        title: '正在生成中',
        message: '录用图还在生成（或等待 PS 响应）。现在关闭会中断本次生成，Photoshop 里可能残留已打开的模板。',
        danger: true,
        confirmText: '仍然退出',
        cancelText: '继续等待',
      })
      if (ok) await forceQuit().catch(() => toast('无法退出，请重试', 'error'))
    })
  }

  listenAppEvent('config-changed', () => {
    void refreshStatus(true)
    refreshTemplates()
    refreshDicts()
  })
  listenAppEvent('record-added', () => {
    void recordForm.value?.refreshDelivery()
    historyVersion.value += 1
    refreshStatus(true)
  })

  // 状态轮询：服务器恢复后自动补传，气泡数字跟着走
  startPolling()
  offerSetup()
}

/** 错误卡片上的「重试启动本机服务」：重新等 sidecar，成功后再走一遍启动流程 */
async function retryBoot() {
  if (bootingRequest) return
  bootingRequest = true
  booting.value = true
  loadError.value = ''
  try {
    const ready = await waitForSidecar()
    booting.value = false
    if (ready) await startAfterReady()
  } finally {
    bootingRequest = false
  }
}

/** 托盘气泡：在线状态 + 今日进度 + 待补传，不开窗也知道全局 */
const serverConfigured = computed(() => isServerUrlConfigured(cfg.value?.server_url))
watch([serverConfigured, serverOk, pending, todayCount], () => {
  if (!hasTauri() || route.value !== 'main') return
  const state = !serverConfigured.value ? '本机模式' : serverOk.value ? '在线' : '离线'
  const text = `${PRODUCT_NAME} · ${state} · 今日已入库 ${todayCount.value ?? '—'} 条 · 待上传 ${pending.value} 条`
  setTrayTooltip(text).catch(() => {})
})

onMounted(async () => {
  // hash 驱动路由由 useHashRoute 监听；这里只负责启动链路
  if (route.value === 'success') return
  await retryBoot()
})
</script>

<template>
  <SuccessNotice v-if="route === 'success'" />

  <template v-else>
  <a href="#main" class="skip-link" @click.prevent="mainContent?.focus()">跳到主内容</a>
  <h1 class="sr-only">{{ PRODUCT_NAME }}</h1>

  <div class="wallpaper" aria-hidden="true" />

  <div class="app" :data-window="route" :data-mode="route === 'main' ? mode : undefined"
    :class="{ 'web-preview': !hasWindowCtl }" @input="cancelFold" @pointerdown="cancelFold" @keydown="cancelFold">
    <!-- 主窗头部：logo + 记录/设置入口 + 窗口控件 + 服务器状态（单行） -->
    <AppHeader
      v-if="route === 'main'"
      :mode="mode" :today="todayCount" :progress="progress"
      :employee="cfg?.employee_name"
      :needs-server="!serverConfigured"
      @mode="switchMode" @expand="expand"
      :server-ok="serverOk"
      :pinned="pinned"
      :docked="docked"
      :pin-busy="pinBusy"
      :dock-busy="dockBusy"
      :history-opening="historyOpening"
      :settings-opening="settingsOpening"
      :theme="theme"
      :theme-busy="themeSaving"
      :has-window-ctl="hasWindowCtl"
      @open-aux="openAux"
      @clear="recordForm?.clearFields()"
      @toggle-pin="togglePin"
      @toggle-dock="toggleDock"
      @toggle-theme="toggleMainTheme"
    />

    <main
      id="main"
      ref="mainContent"
      tabindex="-1"
      class="body"
      :class="{ bare: route !== 'main', 'settings-body': route === 'settings' && !booting && !loadError }"
    >
      <!-- 启动中：虚线圆旋转，比静态圆更像"还活着"；spin keyframes 与搜索刷新共用 -->
      <div v-if="booting" class="empty booting">
        <span class="e-ico">
          <svg viewBox="0 0 16 16" width="20" height="20">
            <circle cx="8" cy="8" r="6" fill="none" stroke="currentColor" stroke-width="1.3" stroke-dasharray="28 12" />
          </svg>
        </span>
        正在启动…
      </div>

      <template v-else>
        <StartupAlerts :load-error="loadError" :configured="!!cfg" :com-available="comAvailable"
          :com-error="comError" :ps-missing="!!ps && !ps.found" :route="route"
          :template-error="templateError" :template-warning="templateWarning"
          @retry="retryBoot" @settings="openSettings('advanced')" @reload="refreshTemplates" />
        <RecordForm
          v-if="route === 'main' && cfg"
          ref="recordForm"
          :key="draftOwner"
          :config="cfg"
          :templates="templates"
          :templates-loaded="templatesLoaded"
          :template-error="templateError"
          :com-unavailable="!comAvailable"
          :partners="partners"
          :ready="ready"
          :missing="missingItems.map((i) => i.short)"
          :missing-detail="missingItems.map((i) => i.label).join('、')"
          @exported="onExported"
          @partners-changed="onPartnersChanged"
          @progress="progress = $event" @fold="autoFold" @attention="expand"
          @busy-change="formBusy = $event"
          @need-settings="openSettings(ready ? 'templates' : 'account')"
        />

        <HistoryPanel
          v-else-if="route === 'history' && cfg"
          :key="historyIdentity"
          :version="historyVersion"
          :config="cfg"
          :templates="templates"
          :partners="partners"
          :server-ok="serverOk"
          @open-settings="openSettings('account')"
        />

        <SettingsPanel
          v-else-if="route === 'settings' && cfg"
          :config="cfg"
          :server-ok="serverOk"
          :ps="ps"
          :templates="templates"
          :all-templates="allTemplates"
          :load-all-templates="refreshAllTemplates"
          :template-dir="templateDir"
          :template-warning="templateWarning"
          :template-error="templateError"
          :templates-loaded="templatesLoaded"
          @saved="onConfigSaved"
          @presets-changed="onPresetsChanged"
          @templates-changed="onTemplatesChanged"
        />
      </template>
    </main>

    <ToastHost v-if="route === 'main'" />
    <SyncStatus
      v-if="route === 'main' && !booting && cfg"
      :key="draftOwner"
      :origins="origins" :target="cfg.server_url" @refresh="refreshStatus()"
      :name="cfg.employee_name" :server-ok="serverOk" :pending="pending" :syncing="syncing"
      :pending-blocked="pendingBlocked" :dead-count="deadCount" :unsynced="unsynced"
      :unsynced-hint="unsyncedHint" :blocked-hint="blockedHint" :blocked-detail="blockedDetail"
      :server-configured="serverConfigured"
      @flush="flushQueue(true)" @retry="retryDead" @settings="openSettings('account')"
    />
  </div>

  <ToastHost v-if="route !== 'main'" />
  <ConfirmDialog />
  </template>
</template>
