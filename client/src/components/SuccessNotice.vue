<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { Check, Clock3, Files, AlertTriangle, X } from 'lucide-vue-next'
import { closeCurrentWindow, listenAppEvent } from '../api/windowCtl'

type NoticeKind = 'saved' | 'synced' | 'queued' | 'duplicate' | 'dead' | 'unsynced'
type NoticePayload = { name?: string; kind?: string; theme?: string; durationMs?: number }

const name = ref('投稿人')
const kind = ref<NoticeKind>('unsynced')
const icon = computed(() => ({ saved: Check, synced: Check, queued: Clock3, duplicate: Files, dead: AlertTriangle, unsynced: AlertTriangle })[kind.value])
let timer: number | undefined
let leaveTimer: number | undefined
let listener: ReturnType<typeof listenAppEvent>
let closeAttempts = 0
const closing = ref(false)
/** 退场动画期间保留窗口，播完再真正关闭 */
const leaving = ref(false)
/** 连续生成时重放入场动画：换 key 让卡片重新挂载 */
const pulse = ref(0)
const LEAVE_MS = 180

function armTimer(ms: number) {
  window.clearTimeout(timer)
  timer = window.setTimeout(() => { void closeNotice() }, ms)
}

function readHash() {
  const query = window.location.hash.split('?')[1] || ''
  const params = new URLSearchParams(query)
  applyPayload(Object.fromEntries(params))
}

function applyPayload(payload: NoticePayload) {
  name.value = payload.name?.trim() || '投稿人'
  if (payload.theme === 'light' || payload.theme === 'dark') document.documentElement.dataset.theme = payload.theme
  if (payload.kind === 'saved' || payload.kind === 'queued' || payload.kind === 'duplicate' || payload.kind === 'dead' || payload.kind === 'unsynced' || payload.kind === 'synced') {
    kind.value = payload.kind
  } else kind.value = 'unsynced'
  const duration = Number(payload.durationMs)
  closeAttempts = 0
  // 上一条正在退场时新结果进来：撤销退场，重新展示并计时
  window.clearTimeout(leaveTimer)
  leaving.value = false
  closing.value = false
  pulse.value++
  armTimer(Number.isFinite(duration) ? Math.min(10000, Math.max(1500, duration)) : 3800)
}

function closeNotice() {
  if (closing.value) return Promise.resolve()
  closing.value = true
  closeAttempts++
  window.clearTimeout(timer)
  // 先播退场动画再请求关窗；动画时长与 CSS 保持一致（reduced-motion 直接关）。
  const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  leaving.value = !reduce
  const requestClose = () => {
    void Promise.resolve(closeCurrentWindow()).catch(() => {
      closing.value = false
      leaving.value = false
      // 自动关闭偶发失败时只补一次；之后保留按钮，避免无限定时调用。
      if (closeAttempts < 2) armTimer(1500)
    })
  }
  if (reduce) requestClose()
  else leaveTimer = window.setTimeout(requestClose, LEAVE_MS)
  return Promise.resolve()
}

const message = () => {
  switch (kind.value) {
    case 'saved': return '图片已保存，可以继续生成'
    case 'queued': return '已生成，等待补传'
    case 'duplicate': return '服务器已有这条记录'
    case 'dead': return '已生成，上传失败'
    case 'unsynced': return '已生成，未同步'
    default: return '录用成功'
  }
}

const detail = () => {
  switch (kind.value) {
    case 'saved': return '服务器同步在后台进行，不影响下一条投稿'
    case 'queued': return '成品已保存在本机，已加入补传队列'
    case 'duplicate': return '请核对本机成品，服务器图片未替换'
    case 'dead': return '已在本机留档，请查看详情处理'
    case 'unsynced': return '未加入补传队列，请联系管理员'
    default: return '图片已保存，记录已同步'
  }
}

// 首帧即使用实际姓名和状态，避免挂载后才从默认的未同步提示切换。
readHash()
onMounted(() => {
  listener = listenAppEvent('success-notice-data', data => applyPayload((data || {}) as NoticePayload))
})

onUnmounted(() => {
  window.clearTimeout(timer)
  window.clearTimeout(leaveTimer)
  void listener?.then(unlisten => unlisten())
})
</script>

<template>
  <main class="success-notice" role="status" aria-live="polite">
    <section class="success-notice-card" :class="[kind, { leaving }]" :key="pulse">
      <div class="success-notice-icon" :class="kind" aria-hidden="true">
        <component :is="icon" :size="24" :stroke-width="2.3" />
      </div>
      <div class="success-notice-copy">
        <strong :title="name">{{ name }}</strong>
        <span>{{ message() }}</span>
        <small>{{ detail() }}</small>
      </div>
      <button class="success-notice-close" type="button" :disabled="closing" :aria-busy="closing"
        aria-label="关闭提示" title="关闭提示" @click="closeNotice"><X :size="16" /></button>
    </section>
  </main>
</template>

<style scoped>
.success-notice {
  width: 100%;
  height: 100%;
  background: var(--surface-solid);
}

.success-notice-card {
  position: relative;
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-7) var(--space-3) var(--space-5);
  color: var(--text);
  background: var(--surface-solid);
  border-radius: var(--r-md);
  overflow: hidden;
  animation: success-notice-in var(--dur-rise) var(--ease-out) both;
}

/* 左侧状态色细条：比整圈描边更轻，状态一眼可辨 */
.success-notice-card::before {
  content: '';
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 3px;
  background: var(--ok);
}
.success-notice-card.queued::before,
.success-notice-card.duplicate::before { background: var(--warn); }
.success-notice-card.dead::before,
.success-notice-card.unsynced::before { background: var(--err); }

.success-notice-card.leaving {
  animation: success-notice-out 180ms ease-in both;
}

.success-notice-icon {
  flex: 0 0 auto;
  width: 44px;
  height: 44px;
  display: grid;
  place-items: center;
  border-radius: 50%;
  color: var(--ok);
  background: var(--ok-soft);
  animation: success-icon-pop 360ms var(--ease-out) 60ms both;
}

.success-notice-icon.queued,
.success-notice-icon.duplicate {
  color: var(--warn);
  background: var(--warn-soft);
}
.success-notice-icon.saved { color: var(--ok); background: var(--ok-soft); }

.success-notice-icon.dead,
.success-notice-icon.unsynced {
  color: var(--err);
  background: var(--err-soft);
}

.success-notice-copy {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: var(--space-1);
}

.success-notice-copy strong {
  font-size: 17px;
  line-height: 1.3;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.success-notice-copy span {
  font-size: 15px;
  font-weight: 650;
  line-height: 1.35;
  overflow-wrap: anywhere;
  animation: success-text-in var(--dur-rise) var(--ease-out) 40ms both;
}

.success-notice-copy small {
  color: var(--muted);
  font-size: 12px;
  line-height: 1.35;
  overflow-wrap: anywhere;
  animation: success-text-in var(--dur-rise) var(--ease-out) 90ms both;
}

.success-notice-close {
  position: absolute;
  top: 8px;
  right: 9px;
  width: 28px;
  height: 28px;
  display: grid;
  place-items: center;
  border: 0;
  border-radius: 8px;
  color: var(--muted);
  background: transparent;
  line-height: 1;
  cursor: pointer;
}

.success-notice-close:hover {
  color: var(--text);
  background: var(--surface-hover);
}

@keyframes success-notice-in {
  from { opacity: 0; transform: scale(.92) translateY(10px); }
  to { opacity: 1; transform: scale(1) translateY(0); }
}

@keyframes success-notice-out {
  from { opacity: 1; transform: scale(1) translateY(0); }
  to { opacity: 0; transform: scale(.96) translateY(6px); }
}

@keyframes success-icon-pop {
  0% { opacity: 0; transform: scale(.5); }
  60% { opacity: 1; transform: scale(1.08); }
  100% { opacity: 1; transform: scale(1); }
}

@keyframes success-text-in {
  from { opacity: 0; transform: translateY(4px); }
  to { opacity: 1; transform: translateY(0); }
}

@media (prefers-reduced-motion: reduce) {
  .success-notice-card,
  .success-notice-card.leaving,
  .success-notice-icon,
  .success-notice-copy span,
  .success-notice-copy small { animation: none; }
}
</style>
