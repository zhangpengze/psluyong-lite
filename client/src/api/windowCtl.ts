/**
 * 窗口行为控制：置顶 / 贴边 / 多窗口 / 跨窗口事件
 *
 * 依赖 tauri.conf.json 的 withGlobalTauri 注入的 window.__TAURI__。
 * 浏览器预览（vite dev 直开）没有注入，所有方法安全降级为 no-op，
 * 界面上的按钮也会隐藏——桌面客户端里才可见。
 */

type TauriGlobal = {
  core: { invoke: (cmd: string, args?: Record<string, unknown>) => Promise<unknown> }
  event: {
    listen: (ev: string, cb: (e: { payload?: unknown }) => void) => Promise<() => void>
  }
}

function tg(): TauriGlobal | null {
  return (window as unknown as { __TAURI__?: TauriGlobal }).__TAURI__ ?? null
}

export function hasTauri(): boolean {
  return tg() !== null
}

export type DockSide = '' | 'left' | 'right' | 'top'

/** 主窗置顶（偏好由 Rust 记住，辅助窗关闭时恢复） */
export async function setMainAlwaysOnTop(on: boolean): Promise<void> {
  await tg()?.core.invoke('set_main_always_on_top', { on })
}

/** 主窗贴边开关：空串 = 取消贴边（方向由 Rust 按"离哪条屏缘近"决定） */
export async function setMainDock(side: DockSide): Promise<void> {
  await tg()?.core.invoke('set_main_dock', { side })
}

/** 主窗贴到"离得最近的那一条屏缘"：贴哪边不让人选，由距离决定 */
export async function dockMainNearest(): Promise<void> {
  await tg()?.core.invoke('dock_main_nearest')
}

/** 拖拽稳定后的自动贴边判定（Rust 里判 24px 边缘距离） */
export async function checkAutoDock(): Promise<void> {
  await tg()?.core.invoke('check_auto_dock')
}

/** 打开（或聚焦）记录窗 / 设置窗；x/y 为 -1 时居中 */
export async function openWindow(kind: 'history' | 'settings', x = -1, y = -1): Promise<void> {
  await tg()?.core.invoke('open_aux_window', { kind, x, y })
}

/** 在操作系统屏幕中央显示独立的生成结果提示窗。 */
export async function showSuccessNotice(name: string, kind: 'saved' | 'synced' | 'queued' | 'duplicate' | 'dead' | 'unsynced', durationMs = 3800, position = 'center'): Promise<void> {
  if (!hasTauri()) return
  await tg()!.core.invoke('show_success_notice', { name, kind, light: document.documentElement.dataset.theme === 'light', durationMs, position })
}

/**
 * 系统「选择文件夹」对话框；取消或浏览器预览返回 null。
 * initial 是输入框里已有的路径，作为对话框的起始目录。
 */
export async function pickFolder(title: string, initial: string): Promise<string | null> {
  if (!hasTauri()) return null
  // 取消由系统返回 null；invoke 失败必须抛给调用方，不能再吞成“用户取消”。
  return (await tg()!.core.invoke('pick_folder', { title, initial })) as string | null
}

export async function pickPhotoshop(): Promise<string | null> {
  if (!hasTauri()) return null
  // 与 pickFolder 一致：取消由系统返回 null；invoke 失败必须抛给调用方。
  return (await tg()!.core.invoke('pick_photoshop')) as string | null
}

/**
 * 主窗高度自适应：宽度不变，只改高（逻辑像素）。
 * 内容比窗口矮就缩，比窗口高就长——迷你窗不该留一大片死白。
 */
export async function setMainHeight(height: number): Promise<void> {
  await tg()?.core.invoke('set_main_height', { height })
}

/** 关闭主窗是否入托盘（设置页开关，同步给 Rust） */
export async function setCloseToTray(on: boolean): Promise<void> {
  await tg()?.core.invoke('set_close_to_tray', { on })
}

/** 托盘气泡：今日进度 + 待补传 */
export async function setTrayTooltip(text: string): Promise<void> {
  await tg()?.core.invoke('set_tray_tooltip', { text })
}

/** 广播事件给所有窗口（生成完成、配置变更） */
export async function broadcastEvent(name: string, payload: unknown = {}): Promise<void> {
  await tg()?.core.invoke('broadcast_event', { name, payload })
}

/** [x, y, width, height] 物理像素；非 Tauri 环境返回 null */
export async function getWindowRect(): Promise<[number, number, number, number] | null> {
  if (!hasTauri()) return null
  try {
    return (await tg()!.core.invoke('get_window_rect')) as [number, number, number, number]
  } catch {
    return null
  }
}

export async function restoreWindowRect(x: number, y: number): Promise<void> {
  await tg()?.core.invoke('restore_window_rect', { x, y })
}

/** 贴边被取消（用户把窗口拖离了边缘）时回调 */
export function listenDockChanged(cb: (side: string | null) => void): void {
  tg()?.event.listen('dock-changed', (e) => {
    const payload = e.payload as { side?: string | null } | undefined
    cb(payload?.side ?? null)
  })
}

/** 生成中点了关闭按钮：Rust 拦下了，这里弹确认 */
export function listenCloseWhileBusy(cb: () => void): void {
  tg()?.event.listen('close-requested-while-busy', () => cb())
}

/** 把「是否在生成」告诉 Rust 外壳，关窗与贴边缩回时由它决定行为 */
export async function setGenerating(busy: boolean): Promise<void> {
  await tg()?.core.invoke('set_generating', { busy })
}

/**
 * 设置窗有未保存改动时点了关闭：Rust 拦下了，这里弹确认。
 * `exitAfterClose` 表示这次不是只关设置窗，而是主窗/托盘正在退出。
 */
export function listenCloseWhileSettingsDirty(cb: (exitAfterClose: boolean) => void): void {
  tg()?.event.listen('close-requested-while-settings-dirty', (event) => {
    const payload = event.payload as { exitAfterClose?: boolean } | undefined
    cb(payload?.exitAfterClose === true)
  })
}

/** 把「设置窗是否有未保存改动」告诉 Rust 外壳，关窗时由它决定是否拦截 */
export async function setSettingsDirty(dirty: boolean): Promise<void> {
  await tg()?.core.invoke('set_settings_dirty', { dirty })
}

/** 关闭当前窗口（设置窗确认丢弃改动后调用；非 Tauri 环境 no-op） */
export async function closeCurrentWindow(): Promise<void> {
  await windowAction('close')
}

export type MainMode = 'standard' | 'compact' | 'float'
export async function setMainMode(mode: MainMode) {
  await tg()?.core.invoke('set_main_mode', { mode })
}

export async function windowAction(action: 'drag' | 'minimize' | 'close' | 'reveal') {
  await tg()?.core.invoke('window_action', { action })
}

/** 解除拦截并真正退出（员工确认「生成中也要退出」后调用） */
export async function forceQuit(): Promise<void> {
  await tg()?.core.invoke('force_close')
}

/** 跨窗口事件：record-added / config-changed 等 */
export function listenAppEvent(name: string, cb: (payload: unknown) => void) {
  return tg()?.event.listen(name, (e) => cb(e.payload))
}

/** 主窗被拖动（含原生标题栏拖动）：防抖稳定后判自动贴边 */
export function listenWindowMoved(cb: () => void): void {
  tg()?.event.listen('tauri://move', () => cb())
}
