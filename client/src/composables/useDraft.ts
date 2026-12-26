/**
 * 表单草稿（localStorage）
 *
 * 投稿页的作者/标题/合作代理/模板定时存本地，员工中途关掉软件、
 * 甚至误触关闭，下次打开都能接着填。比参考项目的 sidecar RPC 方案
 * 更轻：不新增后端接口，刷新页面同样有效。
 *
 * 用法：
 *   const draft = useDraft('record', () => ({ author: author.value, ... }))
 *   draft.load() -> T | null   // 启动时恢复
 *   draft.clear()              // 成功提交后清掉
 */

import { onUnmounted, watch } from 'vue'

const PREFIX = 'psluyong-lite.draft.'
const DEBOUNCE_MS = 500

interface DraftStore<T extends object> {
  load(): T | null
  clear(): void
}

export function useDraft<T extends object>(name: string, source: () => T): DraftStore<T> {
  const key = PREFIX + name
  let timer: number | undefined

  function load(): T | null {
    try {
      const raw = localStorage.getItem(key)
      if (!raw) return null
      const data = JSON.parse(raw) as T
      return data && typeof data === 'object' ? data : null
    } catch {
      return null
    }
  }

  function cancelPending() {
    window.clearTimeout(timer)
    timer = undefined
  }

  function flush() {
    if (timer === undefined) return
    cancelPending()
    try {
      localStorage.setItem(key, JSON.stringify(source()))
    } catch {
      /* 存储写满或禁用时不阻断录入 */
    }
  }

  function clear() {
    cancelPending()
    try {
      localStorage.removeItem(key)
    } catch {
      /* 隐私模式等场景下忽略 */
    }
  }

  watch(
    source,
    () => {
      window.clearTimeout(timer)
      timer = window.setTimeout(flush, DEBOUNCE_MS)
    },
    { deep: true, flush: 'sync' },
  )

  window.addEventListener('pagehide', flush)
  onUnmounted(() => {
    window.removeEventListener('pagehide', flush)
    flush()
  })

  return { load, clear }
}
