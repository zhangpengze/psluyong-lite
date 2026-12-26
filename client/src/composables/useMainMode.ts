import { nextTick, onUnmounted, ref, watch, type Ref } from 'vue'
import { setMainMode, setMainDock, type MainMode } from '../api/windowCtl'
import { useToast } from './useToast'
import { useConfirm } from './useConfirm'
import type { Route } from './useHashRoute'

const KEY = 'psluyong-lite.mode'
export const AUTO_FOLD = 'psluyong-lite.auto-fold'

export function useMainMode(route: Ref<Route>, booting: Ref<boolean>, docked: Ref<boolean>) {
  const mode = ref<MainMode>('standard')
  const progress = ref('')
  const { confirmState } = useConfirm()
  const { toast } = useToast()
  let previous: MainMode = 'standard'
  let foldTimer: number | undefined
  let changing = Promise.resolve()

  function switchMode(next: MainMode) {
    window.clearTimeout(foldTimer)
    foldTimer = undefined
    changing = changing.then(async () => {
      if (next === mode.value || route.value !== 'main') return
      if (next === 'float' && (booting.value || confirmState.value)) return
      // 收纳时停止旧尺寸的贴边动画，避免展开后窗口仍藏在屏幕外。
      if (docked.value) await setMainDock('')
      await setMainMode(next)
      mode.value = next
      if (next !== 'float') previous = next
      try {
        localStorage.setItem(KEY, previous)
        localStorage.setItem(`${KEY}.folded`, String(next === 'float'))
      } catch { /* 仅本次生效 */ }
      await nextTick()
      if (next !== 'float') document.querySelector<HTMLInputElement>('[aria-label="作者"]')?.focus()
    }).catch(() => { toast('切换窗口模式失败', 'error') })
    return changing
  }

  function expand() {
    return switchMode(previous)
  }

  function autoFold() {
    try {
      if (localStorage.getItem(AUTO_FOLD) !== 'true') return
    } catch { return }
    window.clearTimeout(foldTimer)
    foldTimer = window.setTimeout(() => switchMode('float'), 3000)
  }

  function cancelFold() {
    window.clearTimeout(foldTimer)
    foldTimer = undefined
  }
  function restoreMode() {
    try {
      previous = localStorage.getItem(KEY) === 'compact' ? 'compact' : 'standard'
      return switchMode(localStorage.getItem(`${KEY}.folded`) === 'true' ? 'float' : previous)
    } catch { return Promise.resolve() }
  }
  watch(confirmState, (dialog) => {
    if (dialog && mode.value === 'float') void expand()
  })
  onUnmounted(cancelFold)
  return { mode, progress, switchMode, expand, restoreMode, autoFold, cancelFold }
}
