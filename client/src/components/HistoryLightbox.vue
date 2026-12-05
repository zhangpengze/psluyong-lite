<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { api, type HistoryItem } from '../api/sidecar'
import { formatTime } from '../utils/history'

/** 记录大图预览：点遮罩或关闭按钮收回（Esc 由 HistoryPanel 统一监听） */
defineProps<{
  item: HistoryItem
}>()
const emit = defineEmits<{ close: []; 'open-output': [] }>()

const closeBtn = ref<HTMLButtonElement | null>(null)
/** 打开灯箱前的焦点元素，关闭时还回去，避免焦点掉到 body */
let lastFocus: HTMLElement | null = null
/** 大图未加载完时灯箱挂 loading（CSS 画转圈），load/error 都摘掉 */
const loading = ref(true)
/** 大图加载失败（文件被清理/网络中断）：给一句说明，别只显示一个破图 */
const failed = ref(false)
const imgEl = ref<HTMLImageElement | null>(null)

function onImgError() {
  loading.value = false
  failed.value = true
}

function imageUrl(item: HistoryItem): string {
  return api.imageUrl(item.id, true, item.created_at)
}

function fmt(iso: string): string {
  return formatTime(iso)
}

/** 焦点陷阱：灯箱内只有关闭按钮可聚焦，Tab / Shift+Tab 都留在它身上 */
function onKeydown(e: KeyboardEvent) {
  if (e.key !== 'Tab') return
  e.preventDefault()
  closeBtn.value?.focus()
}

onMounted(() => {
  lastFocus = document.activeElement as HTMLElement | null
  void nextTick(() => {
    closeBtn.value?.focus()
    // 图片命中缓存时可能在监听器挂上之前就 complete，load 事件不再触发
    if (imgEl.value?.complete) {
      loading.value = false
      if (imgEl.value.naturalWidth === 0) failed.value = true
    }
  })
})

onBeforeUnmount(() => {
  lastFocus?.focus?.()
})
</script>

<template>
  <div
    class="lightbox"
    :class="{ loading }"
    role="dialog"
    aria-modal="true"
    aria-label="记录预览"
    @click.self="emit('close')"
    @keydown="onKeydown"
  >
    <img
      v-show="!failed"
      ref="imgEl"
      :src="imageUrl(item)"
      :alt="`《${item.title || '未命名记录'}》的录用图预览`"
      @load="loading = false"
      @error="onImgError"
    />
    <div v-if="failed" class="lb-fail">大图加载失败：文件可能已被清理，或网络中断。可稍后重试。</div>
    <div class="lb-caption">
      {{ item.title || '(无标题)' }}
      <div class="lb-sub">{{ item.author }} · {{ item.template_name }} · {{ fmt(item.created_at) }}</div>
      <button type="button" class="lb-open" @click="emit('open-output')">打开输出文件夹</button>
    </div>
    <button ref="closeBtn" class="lb-close" title="关闭" aria-label="关闭预览" @click="emit('close')">&times;</button>
  </div>
</template>
