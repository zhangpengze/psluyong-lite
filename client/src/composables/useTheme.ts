/**
 * 主题状态与一键切换（composable）
 *
 * applyTheme 同步到 document（data-theme），toggleTheme 负责持久化并广播给
 * 记录窗 / 设置窗。主题以服务端配置为准（换机器/重装不丢偏好）。
 */

import { onMounted, onUnmounted, ref } from 'vue'
import { api } from '../api/sidecar'
import { broadcastEvent } from '../api/windowCtl'
import { useToast } from './useToast'

export function useTheme() {
  const { toast } = useToast()
  const theme = ref<'dark' | 'light'>('dark')
  const preference = ref<'dark' | 'light' | 'system'>('dark')
  const themeSaving = ref(false)
  let media: MediaQueryList | undefined

  function systemTheme(): 'dark' | 'light' {
    return typeof window !== 'undefined' && window.matchMedia?.('(prefers-color-scheme: light)').matches ? 'light' : 'dark'
  }

  /**
   * 切换主题时整页颜色/背景/描边/阴影几乎同时变化，若各元素的 --dur-base 过渡
   * 一起触发，会出现"涂抹"而非干脆切换。按 better-ui 配方：临时禁用全部过渡、
   * 强制回流让 new 主题无动画落地，再在下一帧恢复过渡。
   */
  function suppressThemeTransitions() {
    const root = document.documentElement
    const style = document.createElement('style')
    style.textContent = '*,*::before,*::after{transition:none !important}'
    root.appendChild(style)
    // 读一次布局强制回流，使新主题在"无过渡"状态下先生效
    void root.offsetHeight
    const restore = () => style.remove()
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(() => requestAnimationFrame(restore))
    } else {
      window.setTimeout(restore, 0)
    }
  }

  function applyTheme(t: 'dark' | 'light' | 'system') {
    const next = t === 'system' ? systemTheme() : t
    if (document.documentElement.dataset.theme && document.documentElement.dataset.theme !== next) {
      suppressThemeTransitions()
    }
    preference.value = t
    theme.value = next
    document.documentElement.dataset.theme = next
    // 顶栏色跟随主题：深色用头部实色 #101524，浅色用白色 #ffffff，让窗口标题栏与头部无缝衔接
    const meta = document.querySelector('meta[name="theme-color"]')
    if (meta) meta.setAttribute('content', next === 'light' ? '#ffffff' : '#101524')
  }

  function applySystemTheme() {
    if (preference.value === 'system') applyTheme('system')
  }

  onMounted(() => {
    media = window.matchMedia?.('(prefers-color-scheme: light)')
    media?.addEventListener?.('change', applySystemTheme)
  })
  onUnmounted(() => media?.removeEventListener?.('change', applySystemTheme))

  /**
   * 主窗头部一键切主题。
   *
   * 设置里原来也有「主题」——同一个开关两处都能改，员工每次都得想一下该去哪儿，
   * 于是撤了。按钮上显示的是**当前**主题的图标（深色=月亮、浅色=太阳），
   * title 说明点下去会变成什么，不用猜。
   */
  async function toggleTheme(): Promise<boolean> {
    if (themeSaving.value) return false
    const previous = preference.value
    const next = theme.value === 'light' ? 'dark' : 'light'
    themeSaving.value = true
    applyTheme(next)
    try {
      const res = await api.saveConfig({ theme: next })
      if (!res.ok) throw new Error(res.error || '主题保存失败')
    } catch {
      // 请求失败时不能让本次点击看起来已经持久化成功。
      if (preference.value === next) applyTheme(previous)
      toast('主题保存失败，已恢复原主题', 'error')
      return false
    } finally {
      themeSaving.value = false
    }
    // 记录窗/设置窗可能开着：它们各自 refreshStatus 时也会读到新配置。
    broadcastEvent('config-changed', { theme: next }).catch(() => {})
    return true
  }

  return { theme, preference, themeSaving, applyTheme, toggleTheme }
}
