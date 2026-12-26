<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { api, type ClientConfig, type PsInfo, type TemplateItem } from '../api/sidecar'
import { useSettingsForm, type Tab } from '../composables/useSettingsForm'
import { useConfirm } from '../composables/useConfirm'
import { isServerUrlConfigured } from '../utils/validate'
import { closeCurrentWindow, forceQuit, hasTauri, listenCloseWhileSettingsDirty, setSettingsDirty, showSuccessNotice } from '../api/windowCtl'
import FirstRunWizard from './FirstRunWizard.vue'
import { useToast } from '../composables/useToast'
import AccountTab from './settings/AccountTab.vue'
import TemplatesTab from './settings/TemplatesTab.vue'
import GenerateTab from './settings/GenerateTab.vue'
import StorageTab from './settings/StorageTab.vue'
import PartnersTab from './settings/PartnersTab.vue'
import NoticeTab from './settings/NoticeTab.vue'
import WindowTab from './settings/WindowTab.vue'
import AdvancedTab from './settings/AdvancedTab.vue'
import { UserRound, Layers, Image, FolderOpen, UsersRound, Bell, PanelsTopLeft, SlidersHorizontal, Info } from 'lucide-vue-next'
import { COMPANY_NAME, DEVELOPER_NAME, PRODUCT_ICON, PRODUCT_NAME } from '../constants'

const props = defineProps<{
  config: ClientConfig | null
  serverOk: boolean
  templateDir?: string
  templateWarning?: string
  templateError?: string
  templatesLoaded?: boolean
  templates: TemplateItem[]
  allTemplates?: TemplateItem[]
  loadAllTemplates?: () => Promise<void>
  /** 本机 Photoshop 的识别结果（由外壳的 /status 轮询带下来，不重复请求） */
  ps: PsInfo | null
}>()
const emit = defineEmits<{ saved: [ClientConfig]; 'templates-changed': []; 'presets-changed': [string[]] }>()

const { toast } = useToast()
const wizard = ref(false)
const { confirm, confirmState } = useConfirm()
const TABS = [
  { key: 'account', label: '连接', icon: UserRound, heading: '员工姓名与服务器连接' },
  { key: 'templates', label: '模板', icon: Layers, heading: '期刊与 PSD 模板' },
  { key: 'generate', label: '生成', icon: Image, heading: '生成偏好' },
  { key: 'storage', label: '保存与备份', icon: FolderOpen, heading: '成品保存与自动备份' },
  { key: 'partners', label: '合作代理', icon: UsersRound, heading: '合作代理预设' },
  { key: 'notice', label: '消息提醒', icon: Bell, heading: '生成结果提示' },
  { key: 'window', label: '窗口', icon: PanelsTopLeft, heading: '窗口行为' },
  { key: 'advanced', label: '高级', icon: SlidersHorizontal, heading: '路径与诊断' },
  { key: 'about', label: '关于', icon: Info, heading: '关于软件' },
] as const
const tab = ref<Tab>('account')
const appVersion = typeof __APP_VERSION__ === 'string' ? __APP_VERSION__ : ''
const tabListEl = ref<HTMLElement | null>(null)
const cardEl = ref<HTMLElement | null>(null)
const needsAccount = computed(() => !props.config?.employee_name.trim() ||
  (!!props.config.server_url.trim() &&
    (!props.config.api_key.trim() || !isServerUrlConfigured(props.config.server_url))))
const { form, autoFold, partnersText, invalidField, dirty, saving, discarding, save, discardChanges } =
  useSettingsForm(props, tab, (config) => emit('saved', config))
const previewingNotice = ref(false)

/** 选项卡采用 roving tabindex：Tab 只进当前页，方向键在组内移动并立即切换。 */
async function onTabKeydown(event: KeyboardEvent, index: number) {
  let next = -1
  if (['ArrowRight', 'ArrowDown'].includes(event.key)) next = (index + 1) % TABS.length
  if (['ArrowLeft', 'ArrowUp'].includes(event.key)) next = (index - 1 + TABS.length) % TABS.length
  if (event.key === 'Home') next = 0
  if (event.key === 'End') next = TABS.length - 1
  if (next < 0) return
  event.preventDefault()
  tab.value = TABS[next].key
  await nextTick()
  tabListEl.value?.querySelectorAll<HTMLButtonElement>('[role="tab"]')[next]?.focus()
}
// 卡片内部滚动后切到另一组，应从该组开头开始读，而不是沿用上一组的滚动位置
watch(tab, async () => {
  await nextTick()
  cardEl.value?.scrollTo({ top: 0 })
  if (tab.value === 'templates' && props.loadAllTemplates) await props.loadAllTemplates()
})
const templateCount = computed(() => props.templates.length)
async function leaveWizard() {
  wizard.value = false
  tab.value = 'account'
  // 跳过也落盘：下次启动不再弹（可从「打开新手引导」随时重来）
  try {
    const res = await api.saveConfig({ setup_wizard_done: true })
    if (res.ok) emit('saved', res.config)
  } catch { /* 落盘失败最多多弹一次，不阻塞返回设置 */ }
}

async function finishWizard(verified: boolean) {
  if (saving.value) return
  form.setup_wizard_done = true
  if (!await saveSettings()) {
    if (invalidField.value) wizard.value = false
    return
  }
  wizard.value = false
  tab.value = verified ? 'templates' : 'advanced'
}

/** 保存/撤销后等配置回填，再把最终的 dirty 状态同步给 Rust，避免刚保存就被当成未保存拦截关窗。 */
async function saveSettings(): Promise<boolean> {
  const ok = await save()
  if (!ok) return false
  await nextTick()
  if (!dirty.value) await queueDirtySync(false, false)
  return true
}

async function discardSettings() {
  await discardChanges()
  await nextTick()
  if (!dirty.value) await queueDirtySync(false, false)
}

async function previewNotice() {
  if (!hasTauri()) return toast('请在桌面客户端预览独立提示窗', 'info')
  if (previewingNotice.value) return
  previewingNotice.value = true
  try {
    await showSuccessNotice('张三', 'synced', form.notice_duration_ms ?? 3800, form.notice_position ?? 'center')
  } catch {
    toast('无法打开提示窗，请重试', 'error')
  } finally {
    previewingNotice.value = false
  }
}

// ---------- 版本与诊断（诊断挂在高级分组里，但数据在挂载时就拉好） ----------
const diag = ref<{ version: string; log_dir: string; machine: string; platform: string } | null>(null)

async function loadDiag() {
  try {
    const s = await api.status()
    diag.value = {
      version: s.version || '—',
      log_dir: s.log_dir || '',
      machine: s.machine || '',
      platform: s.platform || '',
    }
  } catch {
    diag.value = null
  }
}

function onKeydown(e: KeyboardEvent) {
  // 确认框开着时（如删模板）Ctrl+S 不该在遮罩后面偷偷保存；保存进行中也不重复触发
  if (confirmState.value || saving.value || e.repeat) return
  if (e.ctrlKey && e.key.toLowerCase() === 's') {
    e.preventDefault()
    if (!wizard.value && dirty.value) void saveSettings()
  }
}

function takeRequestedTab(event?: StorageEvent) {
  const key = 'psluyong-lite.open-tab'
  if (event && event.key !== key) return
  try {
    const target = localStorage.getItem(key)
    if (target === 'wizard') {
      localStorage.removeItem(key)
      if (dirty.value || saving.value) return toast('请先保存或撤销当前修改，再打开引导', 'warning')
      wizard.value = true
    } else if (TABS.some((t) => t.key === target)) {
      if (wizard.value) return
      tab.value = target as Tab
      localStorage.removeItem(key)
    }
  } catch { /* 存储不可用时保留默认分组 */ }
}
onMounted(() => {
  takeRequestedTab()
  window.addEventListener('storage', takeRequestedTab)
  window.addEventListener('keydown', onKeydown)
  void loadDiag()
  // 重开设置窗时重置脏标志：上一轮若异常退出可能留下 dirty=true
  void queueDirtySync(false)
  listenCloseWhileSettingsDirty(handleDirtyClose)
})
onUnmounted(() => {
  window.removeEventListener('keydown', onKeydown)
  window.removeEventListener('storage', takeRequestedTab)
})

// ==================== 未保存改动：关窗前拦截确认（仅桌面端 Tauri）====================
// dirty 同步给 Rust：关窗时若为 true，Rust 拦下 CloseRequested 并发事件到这里弹确认；
// 保存 / 重置后 dirty 变 false，Rust 自动放行。非 Tauri 环境全部 no-op。
let dirtySync = Promise.resolve()
let dirtySyncWarned = false
function queueDirtySync(v: boolean, reportFailure = true): Promise<boolean> {
  if (!hasTauri()) return Promise.resolve(true)
  const run = dirtySync.then(async () => {
    try {
      await setSettingsDirty(v)
      dirtySyncWarned = false
      return true
    } catch {
      if (reportFailure && !dirtySyncWarned) {
        dirtySyncWarned = true
        try { toast('无法同步未保存状态，关闭窗口前请先保存设置', 'warning') } catch { /* 状态同步仍按失败处理 */ }
      }
      return false
    }
  })
  dirtySync = run.then(() => {})
  return run
}
watch(dirty, (v) => {
  void queueDirtySync(v)
}, { flush: 'sync' })

let handlingDirtyClose = false

async function handleDirtyClose(exitAfterClose = false) {
  if (handlingDirtyClose) return
  if (saving.value) return toast('正在保存，请稍候再关闭', 'info')
  handlingDirtyClose = true
  try {
    // Rust 可能刚读到保存前的 dirty，随后保存已经完成。配置已干净时直接放行，
    // 不能再用“未保存”拦截一次已经保存成功的正常关窗。
    if (dirty.value) {
      const ok = await confirm({
        title: '有未保存的改动',
        message: exitAfterClose
          ? '设置还没保存，现在退出会丢弃这些改动。'
          : '你修改了设置但还没保存，现在关闭会丢弃这些改动。',
        danger: true,
        confirmText: exitAfterClose ? '丢弃并退出' : '丢弃并关闭',
        cancelText: '继续编辑',
      })
      if (!ok) return
    }
    // 放行失败时 Rust 仍会拦截关闭，不能继续调用关闭命令后误报成“关窗失败”。
    if (!await queueDirtySync(false, false)) {
      return toast('无法同步未保存状态，请稍后重试关闭窗口', 'warning')
    }
    try {
      if (exitAfterClose) await forceQuit()
      else await closeCurrentWindow()
    } catch {
      // 窗口没关掉时恢复保护，避免下一次关闭绕过未保存确认。
      const needsProtection = dirty.value
      const restored = await queueDirtySync(needsProtection, false)
      if (!needsProtection || restored) {
        toast(exitAfterClose ? '无法退出，请重试' : '无法关闭设置窗，请重试', 'error')
      } else {
        toast('窗口未关闭，且未保存保护恢复失败；请先保存设置后再操作', 'error')
      }
    }
  } finally {
    handlingDirtyClose = false
  }
}
</script>

<template>
  <FirstRunWizard v-if="wizard" :form="form" :template-count="templateCount" :saving="saving"
    :templates-loaded="templatesLoaded" :template-error="templateError" :template-warning="templateWarning"
    @finish="finishWizard" @skip="leaveWizard" />
  <div v-else class="stack set">
    <!-- 分组标签：每组内容都在一屏内，设置页不再需要滚 2.75 屏 -->
    <nav ref="tabListEl" class="set-tabs" role="tablist" aria-label="设置分组" aria-orientation="vertical">
      <button
        v-for="(t, index) in TABS"
        :id="`settings-tab-${t.key}`"
        :key="t.key"
        role="tab"
        :aria-selected="tab === t.key"
        :aria-controls="`settings-panel-${t.key}`"
        :tabindex="tab === t.key ? 0 : -1"
        :class="{ active: tab === t.key }"
        @click="tab = t.key"
        @keydown="onTabKeydown($event, index)"
      >
        <component :is="t.icon" :size="16" aria-hidden="true" />{{ t.label }}<span v-if="t.key === 'templates'" class="tab-badge">{{ templateCount }}</span>
      </button>
      <span v-if="appVersion" class="set-version">v{{ appVersion }}</span>
    </nav>
    <h2>
      {{ TABS.find(t => t.key === tab)?.heading }}
      <small v-if="tab === 'account' && needsAccount && !templateCount">1/2</small>
      <button v-else-if="tab === 'account' && !templateCount && !dirty && !saving"
        type="button" class="link" @click="tab = 'templates'">下一步：导入期刊模板</button>
      <small v-else-if="tab === 'templates' && !needsAccount && !templateCount">2/2</small>
    </h2>

    <!-- 各设置表单拆到子组件，卡片壳与切换留在这里 -->
    <div v-if="tab === 'account'" id="settings-panel-account" ref="cardEl" class="card" role="tabpanel" aria-labelledby="settings-tab-account">
      <button type="button" class="link guide-link" :disabled="dirty || saving" :title="dirty ? '请先保存或撤销当前修改' : '按步骤完成初始设置'" @click="wizard = true">打开新手引导</button>
      <AccountTab :form="form" :saved="config" :server-ok="serverOk" :invalid-field="invalidField" @submit="saveSettings" />
    </div>

    <div v-else-if="tab === 'templates'" id="settings-panel-templates" ref="cardEl" class="card" role="tabpanel" aria-labelledby="settings-tab-templates">
      <TemplatesTab :templates="allTemplates ?? templates" :journal-presets="config?.journal_presets ?? []"
        :template-dir="templateDir" :template-warning="templateWarning"
        :template-error="templateError" :templates-loaded="templatesLoaded"
        @presets-changed="emit('presets-changed', $event)"
        @templates-changed="emit('templates-changed')" />
    </div>

    <div v-else-if="tab === 'generate'" id="settings-panel-generate" ref="cardEl" class="card" role="tabpanel" aria-labelledby="settings-tab-generate">
      <GenerateTab :form="form" />
    </div>

    <div v-else-if="tab === 'storage'" id="settings-panel-storage" ref="cardEl" class="card" role="tabpanel" aria-labelledby="settings-tab-storage">
      <StorageTab :form="form" :saved="config" :invalid-field="invalidField" />
    </div>
    <div v-else-if="tab === 'partners'" id="settings-panel-partners" ref="cardEl" class="card" role="tabpanel" aria-labelledby="settings-tab-partners">
      <PartnersTab v-model="partnersText" />
    </div>
    <div v-else-if="tab === 'notice'" id="settings-panel-notice" ref="cardEl" class="card" role="tabpanel" aria-labelledby="settings-tab-notice">
      <NoticeTab :form="form" :previewing="previewingNotice" @preview="previewNotice" />
    </div>

    <div v-else-if="tab === 'window'" id="settings-panel-window" ref="cardEl" class="card" role="tabpanel" aria-labelledby="settings-tab-window">
      <WindowTab v-model="autoFold" :form="form" />
    </div>

    <div v-else-if="tab === 'advanced'" id="settings-panel-advanced" ref="cardEl" class="card" role="tabpanel" aria-labelledby="settings-tab-advanced">
      <AdvancedTab :form="form" :dirty="dirty" :ps="ps" :diag="diag" :template-count="templateCount" :invalid-field="invalidField" />
    </div>

    <div v-else id="settings-panel-about" ref="cardEl" class="card" role="tabpanel" aria-labelledby="settings-tab-about">
      <div class="about-product">
        <img :src="PRODUCT_ICON" width="64" height="64" alt="" />
        <div>
          <strong>{{ PRODUCT_NAME }}</strong>
          <span v-if="appVersion">版本 {{ appVersion }}</span>
        </div>
      </div>
      <dl class="about-info">
        <dt>公司名称</dt><dd>{{ COMPANY_NAME }}</dd>
        <dt>软件开发者</dt><dd>{{ DEVELOPER_NAME }}</dd>
      </dl>
    </div>

    <!-- 保存栏：只有改过东西才出现。常驻一条 53px 的空栏等于天天提醒
         "你还没改"，改完它自己滑走，比一句"已保存"更有说服力。 -->
    <div v-if="dirty" class="save-bar">
      <span class="sb-hint">
        <span class="sb-dot" />
        有未保存的改动
      </span>
      <button type="button" class="link" :disabled="saving || discarding" @click="discardSettings">{{ discarding ? '正在撤销…' : '撤销修改' }}</button>
      <button class="btn sm save-btn" title="保存设置 (Ctrl+S)" :disabled="saving" @click="saveSettings">
        {{ saving ? '保存中…' : '保存设置' }}
      </button>
    </div>
  </div>
</template>
