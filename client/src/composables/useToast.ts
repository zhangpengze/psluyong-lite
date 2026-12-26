/**
 * 轻量本地 toast 队列（模块级单例）
 *
 * 单窗口应用：所有组件共享一个队列，ToastHost.vue 负责渲染。
 * 用法：
 *   const { toast } = useToast()
 *   toast('已保存', 'success')
 */

import { ref } from 'vue'

type ToastType = 'success' | 'warning' | 'error' | 'info'

interface ToastItem {
  id: number
  type: ToastType
  text: string
}

const toasts = ref<ToastItem[]>([])
let seq = 0
/** 每条 toast 的倒计时：悬停时暂停，移开后只消耗剩余时间 */
const timers = new Map<number, number>()
const remaining = new Map<number, number>()
const startedAt = new Map<number, number>()
/** 同一条文本正在展示时不再重复堆叠，避免连点刷屏 */
const lastShown = new Map<string, number>()

function clearTimer(id: number) {
  const timer = timers.get(id)
  if (timer !== undefined) window.clearTimeout(timer)
  timers.delete(id)
  startedAt.delete(id)
}

function dismiss(id: number) {
  clearTimer(id)
  remaining.delete(id)
  const idx = toasts.value.findIndex((t) => t.id === id)
  if (idx >= 0) toasts.value.splice(idx, 1)
}

function scheduleDismiss(id: number, ms: number) {
  clearTimer(id)
  remaining.set(id, ms)
  startedAt.set(id, Date.now())
  timers.set(id, window.setTimeout(() => dismiss(id), ms))
}

function pauseToast(id: number) {
  if (!timers.has(id)) return
  const elapsed = Date.now() - (startedAt.get(id) ?? Date.now())
  remaining.set(id, Math.max(0, (remaining.get(id) ?? 0) - elapsed))
  clearTimer(id)
}

function resumeToast(id: number) {
  if (timers.has(id) || !toasts.value.some((t) => t.id === id)) return
  const ms = remaining.get(id) ?? 0
  if (ms <= 0) dismiss(id)
  else scheduleDismiss(id, ms)
}

function toast(text: string, type: ToastType = 'success', duration?: number): number {
  // 1.2 秒内相同文本 + 相同类型只更新不新增
  const key = `${type}:${text}`
  const now = Date.now()
  const last = lastShown.get(key)
  if (last !== undefined && now - last < 1200) {
    const existing = toasts.value.find((t) => `${t.type}:${t.text}` === key)
    if (existing) return existing.id
  }
  for (const [textKey, time] of lastShown) {
    if (now - time >= 1200) lastShown.delete(textKey)
  }
  lastShown.set(key, now)

  const item: ToastItem = { id: ++seq, type, text }
  toasts.value.push(item)
  // 错误往往带着需要读完的处理建议；成功提示 1.8 秒，错误给 8 秒
  const life = duration ?? (type === 'error' ? 8000 : type === 'warning' ? 4800 : 1800)
  if (life > 0) scheduleDismiss(item.id, life)
  return item.id
}

export function useToast() {
  return { toasts, toast, dismiss, pauseToast, resumeToast }
}
