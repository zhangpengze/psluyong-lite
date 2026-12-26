/**
 * 主窗窗口控制（composable）：置顶 / 贴边 / 位置记忆 / 打开子窗
 *
 * 浏览器预览里 hasTauri() 为 false，按钮隐藏、方法 no-op。
 * 贴哪边不从配置里读——由 Rust 按"窗口离哪条屏缘近"决定，
 * dock-changed 回来后只把"上次贴到哪边"落盘，纯粹是下次启动还原用的状态。
 */

import { getCurrentInstance, onUnmounted, ref, type Ref } from 'vue'
import { api, type ClientConfig } from '../api/sidecar'
import {
  checkAutoDock,
  dockMainNearest,
  getWindowRect,
  hasTauri,
  listenDockChanged,
  listenWindowMoved,
  openWindow,
  restoreWindowRect,
  setCloseToTray,
  setMainAlwaysOnTop,
  setMainDock,
  type DockSide,
} from '../api/windowCtl'
import type { Route } from './useHashRoute'
import { useToast } from './useToast'

interface WindowControlsOptions {
  /** 位置记忆 / 子窗坐标都要读配置 */
  cfg: Ref<ClientConfig | null>
  /** 记录窗 / 设置窗 / 主窗各自记住不同的坐标字段 */
  route: Ref<Route>
}

export function useWindowControls(opts: WindowControlsOptions) {
  const { toast } = useToast()
  const hasWindowCtl = ref(hasTauri())
  const pinned = ref(false)
  const docked = ref(false)
  const pinBusy = ref(false)
  const dockBusy = ref(false)
  const historyOpening = ref(false)
  const settingsOpening = ref(false)
  let rectTimer: number | undefined
  let moveTimer: number | undefined
  let rectSaving = false
  /** 启动期的程序化位移（恢复位置/贴边）不触发自动贴边，就绪后再武装 */
  let autoDockArmed = false
  type ApplyResult = 'ok' | 'failed' | 'superseded'
  let pinVersion = 0
  let pinQueue: Promise<void> = Promise.resolve()
  let dockVersion = 0
  let dockQueue: Promise<void> = Promise.resolve()
  let closeVersion = 0
  let closeQueue: Promise<void> = Promise.resolve()
  let saveQueue: Promise<void> = Promise.resolve()

  async function applyPin(on: boolean): Promise<ApplyResult> {
    const version = ++pinVersion
    pinBusy.value = true
    const run = pinQueue.then(() => setMainAlwaysOnTop(on))
    pinQueue = run.catch(() => {})
    try {
      await run
      if (version === pinVersion) pinned.value = on
      return 'ok'
    } catch {
      return version === pinVersion ? 'failed' : 'superseded'
    } finally {
      if (version === pinVersion) pinBusy.value = false
    }
  }

  async function applyDock(action: () => Promise<void>, nextDocked: boolean): Promise<ApplyResult> {
    const version = ++dockVersion
    dockBusy.value = true
    const run = dockQueue.then(action)
    dockQueue = run.catch(() => {})
    try {
      await run
      if (version === dockVersion) docked.value = nextDocked
      return 'ok'
    } catch {
      return version === dockVersion ? 'failed' : 'superseded'
    } finally {
      if (version === dockVersion) dockBusy.value = false
    }
  }

  async function applyCloseToTray(on: boolean): Promise<ApplyResult> {
    const version = ++closeVersion
    const run = closeQueue.then(() => setCloseToTray(on))
    closeQueue = run.catch(() => {})
    try {
      await run
      return 'ok'
    } catch {
      return version === closeVersion ? 'failed' : 'superseded'
    }
  }

  async function togglePin() {
    if (pinBusy.value) return
    const next = !pinned.value
    const result = await applyPin(next)
    if (result === 'superseded') return
    if (result === 'failed') {
      toast('窗口置顶切换失败，请重试', 'error')
      return
    }
    if (!await saveAndSync({ always_on_top: next })) {
      toast('置顶已切换，但未能保存设置', 'warning')
    }
  }

  /**
   * 主窗上的贴边按钮：开 / 关。
   * 方向不在这里选——贴哪边由 Rust 按"窗口离哪条屏缘近"决定。
   * dock-changed 回来后只负责把"上次贴到哪边"落盘。
   */
  async function toggleDock() {
    if (dockBusy.value) return
    const wasDocked = docked.value
    const result = await applyDock(
      () => wasDocked ? setMainDock('') : dockMainNearest(),
      !wasDocked,
    )
    if (result === 'failed') {
      toast('窗口贴边切换失败，请重试', 'error')
    }
  }

  /** 打开记录窗 / 设置窗：带上各自记住的位置，没有就居中 */
  function openAux(kind: 'history' | 'settings'): Promise<void> | undefined {
    if (!hasTauri()) {
      // 浏览器预览：没有多窗口，用 hash 路由原地看页面
      window.location.hash = `#/${kind}`
      return
    }
    const opening = kind === 'history' ? historyOpening : settingsOpening
    if (opening.value) return
    const x = kind === 'history' ? opts.cfg.value?.history_win_x ?? -1 : opts.cfg.value?.settings_win_x ?? -1
    const y = kind === 'history' ? opts.cfg.value?.history_win_y ?? -1 : opts.cfg.value?.settings_win_y ?? -1
    opening.value = true
    // 开窗失败必须说出来：以前这里静默 catch，员工点了「记录 / 设置」看不到任何反应
    return openWindow(kind, x, y)
      .catch(() => { toast('窗口打开失败，请重试', 'error') })
      .finally(() => { opening.value = false })
  }

  /**
   * 保存配置并把结果合并回本地快照。
   *
   * 必须回写：`rememberWindowRect` 的"变了才写"是拿 cfg 里的旧坐标比的，
   * 不回写的话比对永远成立，每个窗口 10 秒一次往磁盘写一遍完全相同的值
   * ——三个窗口叠加就是每分钟十几次来回重写 config.json，纯属给文件写坏
   * 制造机会。
   */
  async function saveAndSync(patch: Partial<ClientConfig>): Promise<boolean> {
    const run = saveQueue.then(async () => {
      try {
        const res = await api.saveConfig(patch)
        if (!res.ok) return false
        if (opts.cfg.value) Object.assign(opts.cfg.value, patch)
        return true
      } catch {
        /* 位置/贴边记忆失败不打扰员工 */
        return false
      }
    })
    saveQueue = run.then(() => {})
    return run
  }

  /** 定期把窗口位置存进配置，下次启动恢复（值没变就不写） */
  async function rememberWindowRect() {
    if (!hasTauri() || docked.value || rectSaving) return
    rectSaving = true
    try {
      const rect = await getWindowRect()
      if (!rect) return
      const [x, y] = rect
      if (opts.route.value === 'history') {
        if (x !== opts.cfg.value?.history_win_x || y !== opts.cfg.value?.history_win_y) {
          await saveAndSync({ history_win_x: x, history_win_y: y })
        }
      } else if (opts.route.value === 'settings') {
        if (x !== opts.cfg.value?.settings_win_x || y !== opts.cfg.value?.settings_win_y) {
          await saveAndSync({ settings_win_x: x, settings_win_y: y })
        }
      } else if (x !== opts.cfg.value?.win_x || y !== opts.cfg.value?.win_y) {
        await saveAndSync({ win_x: x, win_y: y })
      }
    } finally {
      rectSaving = false
    }
  }

  async function applyWindowPrefs(c: ClientConfig) {
    // 只有主窗能应用：restore_window_rect 作用于"调用它的那个窗口"，记录窗/设置窗
    // 调它就会被挪到主窗上次的坐标；set_main_always_on_top / set_main_dock 则会
    // 把开辅助窗时"主窗让出置顶"撤掉。三个窗口各跑一份启动流程，这里必须拦。
    if (!hasTauri() || opts.route.value !== 'main') return
    if (c.win_x !== -1 || c.win_y !== -1) {
      // 先恢复上次的窗口位置；若贴边，dock 命令会再接管位置
      try {
        await restoreWindowRect(c.win_x, c.win_y)
      } catch {
        toast('无法恢复上次窗口位置，已使用系统默认位置', 'warning')
      }
    }
    if (await applyPin(c.always_on_top) === 'failed') {
      pinned.value = false
      toast('恢复窗口置顶设置失败，请重试', 'error')
    }
    if (await applyCloseToTray(!!c.close_to_tray) === 'failed') {
      toast('恢复关闭到托盘设置失败，请重试', 'error')
    }
    if (c.dock_side === 'left' || c.dock_side === 'right' || c.dock_side === 'top') {
      if (await applyDock(() => setMainDock(c.dock_side as DockSide), true) === 'failed') {
        docked.value = false
        toast('恢复窗口贴边设置失败，请重试', 'error')
      }
    }
  }

  /** 设置保存后的窗口类偏好（只有主窗能应用：命令在 Rust 里固定操作 main 标签） */
  async function applyWindowConfigDiff(prev: ClientConfig | null, next: ClientConfig) {
    if (!hasTauri()) return
    if (!prev || prev.always_on_top !== next.always_on_top) {
      void applyPin(next.always_on_top).then((result) => {
        if (result === 'failed') toast('窗口置顶设置失败，请重试', 'error')
      })
    }
    if (!prev || prev.dock_side !== next.dock_side) {
      const side = next.dock_side as DockSide
      void applyDock(
        () => setMainDock(side),
        side === 'left' || side === 'right' || side === 'top',
      ).then((result) => {
        if (result === 'failed') toast('窗口贴边设置失败，请重试', 'error')
      })
    }
    if (!prev || prev.close_to_tray !== next.close_to_tray) {
      void applyCloseToTray(next.close_to_tray).then((result) => {
        if (result === 'failed') toast('关闭到托盘设置失败，请重试', 'error')
      })
    }
  }

  /**
   * 本地服务就绪后的窗口三件套监听：贴边状态回写、位置记忆定时器、
   * 拖到边缘自动贴边（监听窗口移动，停止 300ms 后让 Rust 判边缘距离。
   * 启动期的程序化位移不算数，就绪 1s 后才武装）。
   */
  function startListeners() {
    listenDockChanged((side) => {
      docked.value = side !== null
      // 只记住"贴在哪一边"。必须"变了才写"：贴边/滑出过程中窗口每次移动都可能
      // 触发 dock-changed，无条件写会把 config.json 变成每秒数次的重写洪流，
      // 主线程被拖到按钮都点不动。与 rememberWindowRect 同一条"变了才写"规则。
      const next = side ?? ''
      if (next !== (opts.cfg.value?.dock_side ?? '')) saveAndSync({ dock_side: next })
    })
    rectTimer = window.setInterval(rememberWindowRect, 10_000)

    // 自动贴边只属于主窗。记录窗 / 设置窗是普通工具窗，若也跟着 moved 去判定，
    // 拖到屏边就会被吸走藏成一条窄缝，窗里的按钮再也点不到——这正是"点了没反应"。
    // Rust 侧的 check_auto_dock 也加了同样的主窗兜底。
    if (opts.route.value === 'main') {
      listenWindowMoved(() => {
        // 已贴边就别再自动贴：滑出/靠边会不断触发 moved，重复 checkAutoDock
        // 会把窗口在两条屏缘之间来回贴、来回抖，点都点不中
        if (!autoDockArmed || docked.value || opts.cfg.value?.auto_dock === false) return
        if (moveTimer) window.clearTimeout(moveTimer)
        moveTimer = window.setTimeout(() => {
          checkAutoDock().catch(() => {})
        }, 300)
      })
      window.setTimeout(() => (autoDockArmed = true), 1000)
    }
  }

  if (getCurrentInstance()) {
    onUnmounted(() => {
      if (rectTimer) window.clearInterval(rectTimer)
      if (moveTimer) window.clearTimeout(moveTimer)
    })
  }

  return {
    hasWindowCtl,
    pinned,
    docked,
    pinBusy,
    dockBusy,
    historyOpening,
    settingsOpening,
    togglePin,
    toggleDock,
    openAux,
    applyWindowPrefs,
    applyWindowConfigDiff,
    startListeners,
  }
}
