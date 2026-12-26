<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { ChevronLeft, ChevronRight, ZoomIn, ZoomOut, X } from 'lucide-vue-next'
import { api, type HistoryItem } from '../api/sidecar'
import { copyText } from '../utils/clipboard'
import { useToast } from '../composables/useToast'
import { formatTime } from '../utils/history'

/** 记录大图预览：点遮罩或关闭按钮收回（Esc 由 HistoryPanel 统一监听） */
const props = defineProps<{
  item: HistoryItem
  items: HistoryItem[]
  openingOutput?: boolean
}>()
const emit = defineEmits<{ close: []; 'open-output': []; view: [item: HistoryItem] }>()

const { toast } = useToast()
async function copyFilename() {
  if (!props.item.image_filename) return
  const ok = await copyText(props.item.image_filename)
  toast(ok ? '文件名已复制' : '复制失败，请手动复制', ok ? 'success' : 'error')
}

const closeBtn = ref<HTMLButtonElement | null>(null)
const stage = ref<HTMLElement>()
const scale = ref(100)
const index = computed(() => props.items.findIndex(i => i.id === props.item.id))
function step(delta: number) {
  if (props.items.length < 2 || index.value < 0) return
  emit('view', props.items[(index.value + delta + props.items.length) % props.items.length])
}
async function zoom(delta: number) {
  const el = stage.value
  if (!el || failed.value || loading.value) return
  const x = (el.scrollLeft + el.clientWidth / 2) / el.scrollWidth
  const y = (el.scrollTop + el.clientHeight / 2) / el.scrollHeight
  scale.value = delta ? Math.max(100, Math.min(400, scale.value + delta)) : 100
  await nextTick()
  el.scrollLeft = x * el.scrollWidth - el.clientWidth / 2
  el.scrollTop = y * el.scrollHeight - el.clientHeight / 2
}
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

function onImgLoad() {
  loading.value = false
  failed.value = false
}

function imageUrl(item: HistoryItem): string {
  return api.imageUrl(item.id, true, item.created_at)
}

function fmt(iso: string): string {
  return formatTime(iso)
}

watch(() => imageUrl(props.item), () => {
  stage.value?.scrollTo?.(0, 0)
  scale.value = 100
  failed.value = false
  loading.value = true
})
function onKeydown(e: KeyboardEvent) {
  if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
    e.preventDefault()
    step(e.key === 'ArrowLeft' ? -1 : 1)
  }
  if (e.key !== 'Tab') return
  e.preventDefault()
  const buttons = Array.from((e.currentTarget as HTMLElement).querySelectorAll<HTMLButtonElement>('button:enabled'))
  const i = buttons.indexOf(document.activeElement as HTMLButtonElement)
  buttons[(i + (e.shiftKey ? -1 : 1) + buttons.length) % buttons.length]?.focus()
}

onMounted(() => {
  lastFocus = document.activeElement as HTMLElement | null
  void nextTick(() => {
    closeBtn.value?.focus()
    // 图片命中缓存时可能在监听器挂上之前就 complete，load 事件不再触发
    if (loading.value && imgEl.value?.complete) {
      loading.value = false
      if (imgEl.value.naturalWidth === 0) failed.value = true
    }
  })
})

onBeforeUnmount(() => {
  void nextTick(() => lastFocus?.focus?.())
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
    <div ref="stage" class="lb-stage" @wheel.prevent="zoom($event.deltaY < 0 ? 25 : -25)" @click.self="emit('close')">
    <img :key="imageUrl(item)" :style="{ width: `${scale}%`, height: `${scale}%` }"
      v-show="!failed"
      ref="imgEl"
      :src="imageUrl(item)"
      :alt="`《${item.title || '未命名记录'}》的录用图预览`"
      @load="onImgLoad"
      @error="onImgError"
    />
    <div v-if="failed" class="lb-fail">大图加载失败：文件可能已被清理，或网络中断。可稍后重试。</div>
    </div>
    <div class="lb-caption">
      <div class="lb-title" :title="item.title">{{ item.title || '(无标题)' }}</div>
      <div class="lb-sub">{{ item.author }} · {{ item.template_name }} · {{ fmt(item.created_at) }}</div>
      <div v-if="item.image_filename" class="lb-sub" :title="item.image_filename">{{ item.image_filename }}</div>
      <div class="lb-actions">
        <span v-if="index >= 0" class="lb-index" aria-live="polite">{{ index + 1 }} / {{ items.length }}</span>
        <button v-if="items.length > 1" title="上一张" @click="step(-1)"><ChevronLeft :size="16" /></button>
        <button title="缩小" :disabled="loading || failed || scale <= 100" @click="zoom(-25)"><ZoomOut :size="16" /></button>
        <button title="适应窗口" :disabled="loading || failed || scale <= 100" @click="zoom(0)">{{ scale }}%</button>
        <button title="放大" :disabled="loading || failed || scale >= 400" @click="zoom(25)"><ZoomIn :size="16" /></button>
        <button v-if="items.length > 1" title="下一张" @click="step(1)"><ChevronRight :size="16" /></button>
        <button v-if="item.image_filename" type="button" @click="copyFilename">复制文件名</button>
        <button type="button" :disabled="openingOutput" :aria-busy="openingOutput" @click="emit('open-output')">
          {{ openingOutput ? '正在打开…' : '打开输出文件夹' }}
        </button>
      </div>
    </div>
    <button ref="closeBtn" class="lb-close" title="关闭" aria-label="关闭预览" @click="emit('close')"><X :size="16" /></button>
  </div>
</template>
