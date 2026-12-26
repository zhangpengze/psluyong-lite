<script setup lang="ts">
import { History, Settings, Pin, PanelLeft, Moon, Sun, Minus, X, Minimize2, Maximize2, PanelTopClose, GripVertical, Ellipsis } from 'lucide-vue-next'
import { ref } from 'vue'
import { PRODUCT_ICON, PRODUCT_NAME } from '../constants'
import { windowAction, type MainMode } from '../api/windowCtl'
import { useToast } from '../composables/useToast'

defineProps<{
  serverOk: boolean
  needsServer?: boolean
  employee?: string
  pinned: boolean
  docked: boolean
  theme: 'dark' | 'light'
  hasWindowCtl: boolean
  mode?: MainMode
  today?: number
  progress?: string
  themeBusy?: boolean
  pinBusy?: boolean
  dockBusy?: boolean
  historyOpening?: boolean
  settingsOpening?: boolean
}>()
const emit = defineEmits<{
  'open-aux': [kind: 'history' | 'settings']
  'toggle-pin': []
  'toggle-dock': []
  'toggle-theme': []
  mode: [mode: MainMode]
  expand: []
  clear: []
}>()

const { toast } = useToast()
const windowBusy = ref<'' | 'minimize' | 'close'>('')
let dragging = false

async function drag(e: MouseEvent) {
  if (e.button !== 0 || (e.target as Element).closest('button') || dragging) return
  dragging = true
  try {
    await windowAction('drag')
  } catch {
    toast('窗口拖动失败，请重试', 'error')
  } finally {
    dragging = false
  }
}

async function runWindowAction(action: 'minimize' | 'close') {
  if (windowBusy.value) return
  windowBusy.value = action
  try {
    await windowAction(action)
  } catch {
    toast(action === 'minimize' ? '窗口最小化失败，请重试' : '关闭窗口失败，请重试', 'error')
  } finally {
    if (windowBusy.value === action) windowBusy.value = ''
  }
}
const more = ref<HTMLElement>()
</script>

<template>
  <header class="header" @mousedown="drag">
    <template v-if="mode === 'float'">
      <GripVertical class="grip" :size="15" />
      <button class="expand-main" title="展开录入窗口 · 今日为本人已入库的成功录用记录" @click="emit('expand')">
        <img class="h-logo" :src="PRODUCT_ICON" alt="" draggable="false" />
        <span>{{ progress || `今日 ${today ?? '—'} 条` }}</span>
      </button>
    </template>
    <template v-else>
      <img class="h-logo" :src="PRODUCT_ICON" :title="PRODUCT_NAME" alt="" draggable="false" />
      <span class="h-title" :title="employee ? `当前员工：${employee}` : PRODUCT_NAME">{{ employee || PRODUCT_NAME }}</span>
    </template>
    <span v-if="needsServer" class="dot off unconfigured" role="status" title="未连接服务器：生成不受影响，记录保存在本机；到设置 → 连接填好地址后自动上传">本机模式</span>
    <span v-else class="dot" :class="serverOk ? 'on' : 'off'" role="status"
      :aria-label="serverOk ? '服务器可连接' : '服务器离线，记录会存在本地'"
      :title="serverOk ? '服务器可连接，连接密钥和 Photoshop 请在设置中检测' : '服务器离线，记录会存在本地'">{{ serverOk ? '' : '离线' }}</span>
    <div v-if="mode !== 'float'" class="h-actions">
      <button class="icon-btn" :disabled="historyOpening" :aria-busy="historyOpening"
        :title="historyOpening ? '正在打开录用记录…' : '我的录用记录'" aria-label="打开我的录用记录"
        @click="emit('open-aux', 'history')"><History /></button>
      <button class="icon-btn" :disabled="settingsOpening" :aria-busy="settingsOpening"
        :title="settingsOpening ? '正在打开设置…' : '设置'" aria-label="打开设置窗口"
        @click="emit('open-aux', 'settings')"><Settings /></button>
      <template v-if="hasWindowCtl">
      <button class="icon-btn" :class="{ active: pinned }" :disabled="pinBusy" :aria-busy="pinBusy"
          :title="pinBusy ? '正在切换置顶状态' : pinned ? '取消置顶' : '置顶窗口'"
          :aria-label="pinned ? '取消置顶' : '置顶窗口'" :aria-pressed="pinned" @click="emit('toggle-pin')"><Pin /></button>
      </template>
      <button v-if="!hasWindowCtl" class="icon-btn" :disabled="themeBusy" :aria-busy="themeBusy" :title="theme === 'light' ? '切换到深色主题' : '切换到浅色主题'"
        :aria-label="theme === 'light' ? '切换到深色主题' : '切换到浅色主题'" @click="emit('toggle-theme')">
        <Moon v-if="theme === 'light'" /><Sun v-else />
      </button>
      <button class="icon-btn more-trigger" title="更多窗口操作" aria-label="更多窗口操作" popovertarget="window-options"><Ellipsis /></button>
      <div id="window-options" ref="more" popover="auto" class="record-menu window-options" @click="more?.hidePopover?.()">
        <button v-if="mode" title="收纳为悬浮条" @click="emit('mode', 'float')"><PanelTopClose :size="14" />收纳为悬浮条</button>
        <button v-if="mode" :title="mode === 'compact' ? '标准模式' : '紧凑模式'"
          @click="emit('mode', mode === 'compact' ? 'standard' : 'compact')">
          <Maximize2 v-if="mode === 'compact'" :size="14" /><Minimize2 v-else :size="14" />
          {{ mode === 'compact' ? '标准模式' : '紧凑模式' }}
        </button>
        <button v-if="hasWindowCtl" :disabled="dockBusy" :aria-busy="dockBusy"
          :aria-label="docked ? '取消贴边隐藏' : '贴边隐藏'" :aria-pressed="docked"
          @click="emit('toggle-dock')"><PanelLeft :size="14" />{{ dockBusy ? '正在切换…' : docked ? '取消贴边隐藏' : '贴边隐藏' }}</button>
        <button v-if="hasWindowCtl" :disabled="themeBusy" :aria-busy="themeBusy" :aria-label="theme === 'light' ? '切换到深色主题' : '切换到浅色主题'" @click="emit('toggle-theme')">
          <Moon v-if="theme === 'light'" :size="14" /><Sun v-else :size="14" />{{ theme === 'light' ? '深色主题' : '浅色主题' }}
        </button>
        <button v-if="mode" @click="emit('clear')"><X :size="14" />清空作者和标题</button>
      </div>
      <template v-if="hasWindowCtl">
        <span class="window-divider" aria-hidden="true" />
        <button class="icon-btn" :disabled="!!windowBusy" :aria-busy="windowBusy === 'minimize'"
          :title="windowBusy === 'minimize' ? '正在最小化…' : '最小化'" aria-label="最小化"
          @click="runWindowAction('minimize')"><Minus /></button>
        <button class="icon-btn close-main" :disabled="!!windowBusy" :aria-busy="windowBusy === 'close'"
          :title="windowBusy === 'close' ? '正在关闭…' : '关闭'" aria-label="关闭"
          @click="runWindowAction('close')"><X /></button>
      </template>
    </div>
  </header>
</template>
