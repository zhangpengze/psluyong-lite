//! Tauri 外壳：负责窗口、托盘、贴边引擎与 Python sidecar 的生命周期。
//!
//! 为什么用 sidecar 而不是纯前端：PS 只能通过 Windows COM 调，
//! 那是 Python(pywin32) 的活，前端碰不到。
//!
//! 窗口模型（迷你化改版后，一主两副）：
//! - main     迷你主窗：只放投稿表单 + 今日状态，默认可置顶、可贴左/右/上三缘
//! - history  记录窗：  按需打开，全量记录 + 筛选 + 行内详情
//! - settings 设置窗：  按需打开，账号/模板/生成/外观与窗口/诊断
//! 三窗通过事件总线（broadcast_event）同步：生成完成、配置变更。
//!
//! 托盘：左键切换主窗显隐，右键菜单（记录/设置/退出）。
//! 关闭主窗 = 隐藏到托盘（防误关），真正退出只在托盘菜单或生成中确认。
//!
//! 单实例：监听 127.0.0.1:48732。首实例持有监听；双开时第二个实例连上
//! 收到本程序的握手消息后通知首实例显示主窗，然后自己退出——否则两个 sidecar
//! 会抢 8765 端口，后起的那个必然启动失败。端口被别的程序占用时
//! （连不上）退化为"当首实例"，不影响使用。

use std::net::TcpListener;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::json;
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::webview::WebviewWindowBuilder;
use tauri::{
    AppHandle, Emitter, Manager, PhysicalPosition, PhysicalSize, Position, WebviewUrl, WebviewWindow,
};

#[cfg(windows)]
mod corners;
mod instance;
mod win_job;

/// 单实例通知端口（sidecar 用 8765，错开）
const INSTANCE_PORT: &str = "127.0.0.1:48732";
/// 首实例的监听器：run() 里绑定，setup() 里起接收线程
static INSTANCE_LISTENER: OnceLock<TcpListener> = OnceLock::new();

struct Sidecar(Mutex<Option<Child>>);

/// 应用退出时置 true，监督线程看到后不再拉起新 sidecar。
struct SidecarStopping(AtomicBool);

/// 是否正在生成（前端生成任务开始/结束时同步过来）。
/// 生成中直接关窗会中断 PS 任务，还可能让 Photoshop 留着打开的模板，
/// 所以 CloseRequested 时要拦下来问一句。
#[derive(Default)]
struct BusyFlag(Mutex<bool>);

/// 设置窗是否有未保存改动（前端编辑时同步过来）。
/// 有改动直接关窗会丢，所以 CloseRequested 时拦下来问一句。
#[derive(Default)]
struct SettingsDirty(Mutex<bool>);

/// 主窗置顶偏好。辅助窗打开时主窗临时让出置顶，辅助窗关闭时按这个恢复。
#[derive(Default)]
struct TopPref(Mutex<bool>);

/// 关闭主窗是否入托盘（设置里可关，默认开）。
#[derive(Default)]
struct CloseToTray(Mutex<bool>);

/// 主窗关闭时由外壳统一决定处理方式，避免“关闭主窗但辅助窗还在”
/// 导致主窗被销毁、客户端却仍在运行且再也无法打开录入页。
#[derive(Debug, PartialEq, Eq)]
enum MainCloseAction {
    ConfirmBusy,
    HideToTray,
    ConfirmSettingsDirty,
    Exit,
}

fn main_close_action(busy: bool, close_to_tray: bool, settings_dirty: bool) -> MainCloseAction {
    if close_to_tray {
        MainCloseAction::HideToTray
    } else if busy {
        MainCloseAction::ConfirmBusy
    } else if settings_dirty {
        MainCloseAction::ConfirmSettingsDirty
    } else {
        MainCloseAction::Exit
    }
}

fn exit_request_action(
    busy: bool,
    settings_dirty: bool,
    busy_confirmed: bool,
) -> MainCloseAction {
    if busy && !busy_confirmed {
        MainCloseAction::ConfirmBusy
    } else if settings_dirty {
        MainCloseAction::ConfirmSettingsDirty
    } else {
        MainCloseAction::Exit
    }
}

/// 托盘图标句柄：状态变化时更新 tooltip（今日 N · 待补传 M）。
#[derive(Default)]
struct TrayHandle(Mutex<Option<tauri::tray::TrayIcon>>);

/// 正在创建中的辅助窗。Tauri 的窗口创建需要等待主线程泵消息，不能持互斥锁
/// 阻塞托盘线程，否则可能互相等死；这里只用原子标志阻止同一窗口重复创建。
static AUX_OPENING: [AtomicBool; 2] = [AtomicBool::new(false), AtomicBool::new(false)];

fn aux_index(kind: &str) -> Option<usize> {
    match kind {
        "history" => Some(0),
        "settings" => Some(1),
        _ => None,
    }
}

struct AuxOpeningGuard(usize);

impl Drop for AuxOpeningGuard {
    fn drop(&mut self) {
        AUX_OPENING[self.0].store(false, Ordering::SeqCst);
    }
}

fn aux_window_active(app: &AppHandle, kind: &str) -> bool {
    let Some(index) = aux_index(kind) else { return false };
    app.get_webview_window(kind).is_some() || AUX_OPENING[index].load(Ordering::SeqCst)
}

/// 是否有除当前正在关闭窗口之外的辅助窗仍在打开或创建中。
fn other_aux_window_active(app: &AppHandle, closing: &str) -> bool {
    ["history", "settings"]
        .into_iter()
        .any(|kind| kind != closing && aux_window_active(app, kind))
}

fn main_top_effective(preference: bool, aux_open: bool) -> bool {
    preference && !aux_open
}

fn yield_main_top(app: &AppHandle) {
    if let Some(main) = app.get_webview_window("main") {
        let _ = main.set_always_on_top(false);
    }
}

fn restore_main_top_if_no_other_aux(app: &AppHandle, closing: &str) {
    if other_aux_window_active(app, closing) {
        return;
    }
    if let Some(main) = app.get_webview_window("main") {
        let pref = app
            .try_state::<TopPref>()
            .and_then(|state| state.0.lock().ok().map(|guard| *guard))
            .unwrap_or(false);
        let _ = main.set_always_on_top(main_top_effective(pref, false));
    }
}

/// 贴边状态。放 Mutex 里供命令与轮询线程共享。
#[derive(Default)]
struct DockState {
    side: Option<String>,
    stop: Option<Arc<AtomicBool>>,
    /// 滑出/缩回动画进行中：此时不判定"用户把窗口拖走了"
    animating: Arc<AtomicBool>,
    /// 最近一次取消贴边的时间：刚拉回窗口时给个宽限，防止立刻被吸回边缘
    last_undock: Option<Instant>,
}

/// 贴边后露出的窄条宽度（物理像素）。太窄点不中，太宽挡内容。
const DOCK_STRIP_PX: i32 = 6;
/// 唤出区域的边缘容差
const EDGE_SLACK_PX: f64 = 8.0;
/// 鼠标离开窗口多久后缩回
const HIDE_DEBOUNCE_MS: u64 = 800;
/// 轮询间隔
const POLL_INTERVAL_MS: u64 = 250;
/// 拖到屏幕边缘多少像素内松手算自动贴边
const AUTO_DOCK_EDGE_PX: i32 = 24;
/// 取消贴边后多久内不再自动贴边
const UNDOCK_GRACE_MS: u128 = 1200;
/// 滑出/缩回动画时长：瞬移太生硬，150ms 缓出刚好
const SLIDE_MS: u64 = 150;

/// Windows 下不给子进程弹黑框
#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// 把本进程 pid 传给子进程：父进程一死，子进程自己退出。
///
/// 不传的后果：Tauri 被任务管理器强杀后 sidecar 还在跑、还占着 8765，下次启动的
/// sidecar 绑不上端口、静默死在 DEVNULL，前端连到的是那个僵尸（busy/配置全是上一
/// 轮的）。约定与 Python 侧 `client/sidecar/parent_watch.py` 的
/// `PARENT_PID_ENV` 必须一致。
const PARENT_PID_ENV: &str = "PSLUYONG_PARENT_PID";

fn parent_pid_env() -> (String, String) {
    (PARENT_PID_ENV.to_string(), std::process::id().to_string())
}

fn tag_parent_pid(cmd: &mut Command) {
    let (key, value) = parent_pid_env();
    cmd.env(key, value);
}

fn command_for(program: impl AsRef<std::ffi::OsStr>) -> Command {
    let mut cmd = Command::new(program);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    cmd
}

/// 找 sidecar 可执行文件/命令。**所有返回路径都经过 tag_parent_pid**，
/// 分散在调用点去加的话早晚漏一处。
fn resolve_sidecar(app: &tauri::AppHandle) -> Option<Command> {
    let mut cmd = resolve_sidecar_raw(app)?;
    tag_parent_pid(&mut cmd);
    Some(cmd)
}

fn dev_sidecar_command() -> Option<Command> {
    let repo_root = std::env::var("PSLUYONG_REPO_ROOT")
        .map(PathBuf::from)
        .unwrap_or_else(|_| {
            // src-tauri -> client -> 仓库根
            PathBuf::from(env!("CARGO_MANIFEST_DIR"))
                .parent()
                .and_then(|p| p.parent())
                .map(PathBuf::from)
                .unwrap_or_else(|| PathBuf::from("."))
        });

    if !repo_root.join("client").join("sidecar").join("server.py").exists() {
        return None;
    }

    let python = std::env::var("PSLUYONG_PYTHON").unwrap_or_else(|_| "python".to_string());
    // 开发模式不走 command_for：sidecar 日志继承到终端，
    // `npm run tauri:dev` 能直接看到 COM 报错，排错不用猜。
    // （打包模式保持 Stdio::null，员工不该看到控制台窗口）
    let mut cmd = Command::new(python);
    cmd.current_dir(&repo_root)
        .args(["-m", "client.sidecar.server"]);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    Some(cmd)
}

fn resolve_sidecar_raw(app: &tauri::AppHandle) -> Option<Command> {
    // 1) 环境变量直指可执行文件（显式覆盖优先）
    if let Ok(exe) = std::env::var("PSLUYONG_SIDECAR_EXE") {
        let path = PathBuf::from(exe);
        if path.exists() {
            return Some(command_for(path));
        }
    }

    // 2) 调试模式先跑当前源码。target 目录可能残留打包版 sidecar-dist，
    // 若先命中它，窗口能打开但本地服务不会启动，且错误不会显示在前端。
    #[cfg(debug_assertions)]
    if let Some(cmd) = dev_sidecar_command() {
        return Some(cmd);
    }

    // 3) 打包模式：资源目录 / 可执行文件同级
    let mut candidates: Vec<PathBuf> = Vec::new();
    if let Ok(resource_dir) = app.path().resource_dir() {
        candidates.push(resource_dir.join("sidecar-dist").join("psluyong-sidecar.exe"));
        candidates.push(resource_dir.join("psluyong-sidecar.exe"));
    }
    if let Ok(exe_dir) = std::env::current_exe().map(|p| p.parent().map(PathBuf::from)) {
        if let Some(dir) = exe_dir {
            candidates.push(dir.join("psluyong-sidecar.exe"));
            candidates.push(dir.join("sidecar").join("psluyong-sidecar.exe"));
        }
    }
    for path in candidates {
        if path.exists() {
            return Some(command_for(path));
        }
    }

    // 4) 非调试构建找不到打包 sidecar 时，仍允许从源码启动。
    #[cfg(not(debug_assertions))]
    if let Some(cmd) = dev_sidecar_command() {
        return Some(cmd);
    }

    None
}

// ==================== 窗口三件套：置顶 / 贴边 / 位置记忆 ====================

/// 主窗置顶（设置页与主窗按钮都走这个；偏好记在 TopPref 里，
/// 辅助窗关闭时按它恢复）
#[tauri::command]
fn set_main_always_on_top(app: AppHandle, on: bool) -> Result<(), String> {
    if let Some(main) = app.get_webview_window("main") {
        // 辅助窗是正在操作的前台窗口：这里只更新偏好，等最后一个辅助窗关闭后再恢复。
        let aux_open = aux_window_active(&app, "history") || aux_window_active(&app, "settings");
        main.set_always_on_top(main_top_effective(on, aux_open))
            .map_err(|e| e.to_string())?;
    }
    if let Some(state) = app.try_state::<TopPref>() {
        if let Ok(mut guard) = state.0.lock() {
            *guard = on;
        }
    }
    Ok(())
}

/// 前端把「是否在生成」同步过来，供关窗拦截与贴边缩回判断
#[tauri::command]
fn set_generating(state: tauri::State<'_, BusyFlag>, busy: bool) {
    if let Ok(mut guard) = state.0.lock() {
        *guard = busy;
    }
}

/// 前端把「设置窗是否有未保存改动」同步过来，供关窗拦截判断
#[tauri::command]
fn set_settings_dirty(state: tauri::State<'_, SettingsDirty>, dirty: bool) {
    if let Ok(mut guard) = state.0.lock() {
        *guard = dirty;
    }
}

/// 所有主动退出都走这里：先处理生成任务，再处理设置窗未保存改动。
/// `busy_confirmed` 只跳过生成确认，不能绕过设置窗的脏数据确认。
fn request_app_exit(app: &AppHandle, busy_confirmed: bool) {
    let busy = app
        .try_state::<BusyFlag>()
        .and_then(|state| state.0.lock().ok().map(|guard| *guard))
        .unwrap_or(false);
    let settings_dirty = app.get_webview_window("settings").is_some()
        && app
            .try_state::<SettingsDirty>()
            .and_then(|state| state.0.lock().ok().map(|guard| *guard))
            .unwrap_or(false);

    match exit_request_action(busy, settings_dirty, busy_confirmed) {
        MainCloseAction::ConfirmBusy => {
            show_main_window(app);
            if let Some(main) = app.get_webview_window("main") {
                let _ = main.emit("close-requested-while-busy", ());
            }
        }
        MainCloseAction::ConfirmSettingsDirty => {
            if let Some(settings) = app.get_webview_window("settings") {
                let _ = settings.unminimize();
                let _ = settings.show();
                let _ = settings.set_focus();
                let _ = settings.emit(
                    "close-requested-while-settings-dirty",
                    json!({ "exitAfterClose": true }),
                );
            }
        }
        MainCloseAction::Exit => app.exit(0),
        MainCloseAction::HideToTray => {
            if let Some(main) = app.get_webview_window("main") {
                let _ = main.hide();
            }
        }
    }
}

/// 员工确认「生成中也要退出」后调用。这里仍会检查设置窗脏数据，
/// 真正退出由确认后的再次调用完成。
#[tauri::command]
fn force_close(app: AppHandle) {
    request_app_exit(&app, true);
}

/// 读取窗口位置与尺寸（物理像素），前端定期存进 sidecar 配置
#[tauri::command]
fn get_window_rect(window: WebviewWindow) -> Result<(i32, i32, u32, u32), String> {
    let pos = window.outer_position().map_err(|e| e.to_string())?;
    let size = window.outer_size().map_err(|e| e.to_string())?;
    Ok((pos.x, pos.y, size.width, size.height))
}

/// 恢复上次的位置。带屏幕边界校验：拔掉显示器后窗口不能"消失"。
fn restore_rect_checked(window: &WebviewWindow, x: i32, y: i32) -> Result<(), String> {
    let monitors = window.available_monitors().map_err(|e| e.to_string())?;
    let size = window.outer_size().map_err(|e| e.to_string())?;
    // 仅凭左上角判断会把“只剩几像素露在屏外”的旧坐标当成有效坐标。
    // 用窗口与显示器的实际交集判断，至少保留 48x48 可操作区域。
    let monitor = monitors.iter().find(|m| {
        let pos = m.position();
        let monitor_size = m.size();
        let left = i64::from(x.max(pos.x));
        let top = i64::from(y.max(pos.y));
        let right = (i64::from(x) + i64::from(size.width))
            .min(i64::from(pos.x) + i64::from(monitor_size.width));
        let bottom = (i64::from(y) + i64::from(size.height))
            .min(i64::from(pos.y) + i64::from(monitor_size.height));
        right - left >= 48 && bottom - top >= 48
    });
    if let Some(monitor) = monitor {
        let area = monitor.work_area();
        let x = x.min(area.position.x + area.size.width.saturating_sub(size.width) as i32).max(area.position.x);
        let y = y.min(area.position.y + area.size.height.saturating_sub(size.height) as i32).max(area.position.y);
        window
            .set_position(Position::Physical(PhysicalPosition::new(x, y)))
            .map_err(|e| e.to_string())
    } else {
        window.center().map_err(|e| e.to_string())
    }
}

#[tauri::command]
fn restore_window_rect(window: WebviewWindow, x: i32, y: i32) -> Result<(), String> {
    restore_rect_checked(&window, x, y)
}

fn overlaps_screen(pos: PhysicalPosition<i32>, size: PhysicalSize<u32>,
                   origin: PhysicalPosition<i32>, screen: PhysicalSize<u32>) -> bool {
    pos.x < origin.x.saturating_add_unsigned(screen.width)
        && pos.y < origin.y.saturating_add_unsigned(screen.height)
        && pos.x.saturating_add_unsigned(size.width) > origin.x
        && pos.y.saturating_add_unsigned(size.height) > origin.y
}

/// 窗口与显示器的可操作交集：至少 48x48 才算"还能用"。
/// 只判"有交集"会把只剩几像素的残窗当成可见——任务栏有图标、屏幕上却
/// 找不到窗口（换分辨率/拔副屏后的真实事故）。贴边窄条由调用方按
/// DockState 豁免，不走这里。
fn usable_on_screen(pos: PhysicalPosition<i32>, size: PhysicalSize<u32>,
                    origin: PhysicalPosition<i32>, screen: PhysicalSize<u32>) -> bool {
    let left = i64::from(pos.x.max(origin.x));
    let top = i64::from(pos.y.max(origin.y));
    let right = (i64::from(pos.x) + i64::from(size.width))
        .min(i64::from(origin.x) + i64::from(screen.width));
    let bottom = (i64::from(pos.y) + i64::from(size.height))
        .min(i64::from(origin.y) + i64::from(screen.height));
    right - left >= 48 && bottom - top >= 48
}

// 拔屏、改分辨率或唤醒后救回不可操作的窗口；正在贴边的主窗除外
// （贴边本来就只露 6px 窄条，属于正常状态，不能每 5 秒被拉回屏幕中间）。
fn watch_displays(app: AppHandle) {
    thread::spawn(move || loop {
        thread::sleep(Duration::from_secs(5));
        if sidecar_stopping(&app) {
            return;
        }
        let Ok(screens) = app.available_monitors() else { continue };
        if screens.is_empty() { continue; }
        let docked_side = app
            .try_state::<Mutex<DockState>>()
            .and_then(|s| s.lock().ok().and_then(|s| s.side.clone()));
        for (label, win) in app.webview_windows() {
            if !win.is_visible().unwrap_or(false) || win.is_minimized().unwrap_or(true) {
                continue;
            }
            let (Ok(pos), Ok(size)) = (win.outer_position(), win.outer_size()) else { continue };
            if label == "main" && docked_side.is_some() {
                // 贴边中：窄条贴着当前屏幕边缘就放行；屏幕变了导致窄条也
                // 不在任何屏幕上时，仍走下面的救回逻辑。
                if screens.iter().any(|m| overlaps_screen(pos, size, *m.position(), *m.size())) {
                    continue;
                }
            } else if screens.iter().any(|m| usable_on_screen(pos, size, *m.position(), *m.size())) {
                continue;
            }
            if label == "main" {
                stop_dock_thread(&app.state::<Mutex<DockState>>());
                if let Ok(mut s) = app.state::<Mutex<DockState>>().lock() {
                    s.side = None;
                }
                let _ = app.emit("dock-changed", json!({ "side": null }));
            }
            let _ = win.center();
        }
    });
}

/// 主窗按内容自适应高度（宽度不动）。
///
/// 迷你主窗只有「模板+合作代理 / 作者 / 标题 / 生成按钮」四行，高度写死必然
/// 留死白：380 高时下方空出 140px 没有任何用途，260 高又装不下生成结果条。
/// 所以高度交给前端量出来，这里只做两件事：逻辑像素换算 + 兜底夹紧。
///
/// 员工手动拖过高度后前端会停止调用（App.vue 里的 autoFit），
/// 因此这里不需要记偏好，也不会和用户的拖拽抢。
#[tauri::command]
fn set_main_height(window: WebviewWindow, height: f64) -> Result<(), String> {
    if !(160.0..=900.0).contains(&height) {
        return Err("height 超出合理范围".into());
    }
    // inner_size 是物理像素，换算回逻辑宽度，避免高 DPI 下窗口被横向拉伸
    let scale = window.scale_factor().map_err(|e| e.to_string())?;
    let size = window.inner_size().map_err(|e| e.to_string())?;
    let width = size.width as f64 / scale;
    window
        .set_size(tauri::LogicalSize::new(width, height))
        .map_err(|e| e.to_string())
}

#[tauri::command]
fn window_action(window: WebviewWindow, action: String) -> Result<(), String> {
    match action.as_str() {
        "drag" => window.start_dragging(),
        "minimize" => window.minimize(),
        "close" => window.close(),
        "reveal" => {
            show_main_window(window.app_handle());
            return Ok(());
        }
        _ => return Err("未知窗口操作".into()),
    }.map_err(|e| e.to_string())
}

#[tauri::command]
fn set_main_mode(window: WebviewWindow, mode: String) -> Result<(), String> {
    if window.label() != "main" { return Err("仅主窗口支持收纳".into()); }
    let (w, h) = match mode.as_str() {
        "standard" => (340., 208.),
        "compact" => (300., 164.),
        "float" => (132., 36.),
        _ => return Err("未知窗口模式".into()),
    };
    let floating = mode == "float";
    let min = if floating { (w, h) } else { (300., 164.) };
    window.set_resizable(!floating).map_err(|e| e.to_string())?;
    window.set_min_size(Some(tauri::LogicalSize::new(min.0, min.1))).map_err(|e| e.to_string())?;
    window.set_size(tauri::LogicalSize::new(w, h)).map_err(|e| e.to_string())?;
    // 从屏幕右下角展开时，让标题栏和主操作仍在当前显示器内。
    if let Some(monitor) = window.current_monitor().map_err(|e| e.to_string())? {
        let area = monitor.work_area();
        let pos = window.outer_position().map_err(|e| e.to_string())?;
        let size = window.outer_size().map_err(|e| e.to_string())?;
        let x = pos.x.min(area.position.x + area.size.width as i32 - size.width as i32).max(area.position.x);
        let y = pos.y.min(area.position.y + area.size.height as i32 - size.height as i32).max(area.position.y);
        if (x, y) != (pos.x, pos.y) {
            window.set_position(PhysicalPosition::new(x, y)).map_err(|e| e.to_string())?;
        }
    }
    Ok(())
}

#[tauri::command]
fn set_close_to_tray(state: tauri::State<'_, CloseToTray>, on: bool) {
    if let Ok(mut guard) = state.0.lock() {
        *guard = on;
    }
}

fn stop_dock_thread(state: &Mutex<DockState>) {
    if let Ok(mut s) = state.lock() {
        if let Some(stop) = s.stop.take() {
            stop.store(true, Ordering::Relaxed);
        }
        s.side = None;
    }
}

/// 贴到屏幕左/右/上边缘：窗口大部分移出屏幕，只露 6px 窄条。
/// 鼠标碰到窄条滑出；离开窗口 0.8s 缩回（生成中不缩）；把窗口拖离边缘 = 取消贴边。
#[tauri::command]
fn dock_window(app: AppHandle, window: WebviewWindow, side: String) -> Result<(), String> {
    if side != "left" && side != "right" && side != "top" {
        return Err("side 只能是 left / right / top".into());
    }
    let state = app.state::<Mutex<DockState>>();
    stop_dock_thread(&state);

    let monitor = window
        .current_monitor()
        .map_err(|e| e.to_string())?
        .ok_or("找不到窗口所在的显示器")?;
    let mpos = monitor.position();
    let msize = monitor.size();
    let wsize = window.outer_size().map_err(|e| e.to_string())?;
    let pos = window.outer_position().map_err(|e| e.to_string())?;

    // 三缘的隐藏位/唤出位：横向贴边只改 x，顶部贴边只改 y
    let (hidden_x, hidden_y, peek_x, peek_y) = match side.as_str() {
        "left" => (mpos.x - wsize.width as i32 + DOCK_STRIP_PX, pos.y, mpos.x, pos.y),
        "right" => (
            mpos.x + msize.width as i32 - DOCK_STRIP_PX,
            pos.y,
            mpos.x + msize.width as i32 - wsize.width as i32,
            pos.y,
        ),
        _ => (
            pos.x,
            mpos.y - wsize.height as i32 + DOCK_STRIP_PX,
            pos.x,
            mpos.y,
        ),
    };

    window
        .set_position(Position::Physical(PhysicalPosition::new(hidden_x, hidden_y)))
        .map_err(|e| e.to_string())?;

    let stop = Arc::new(AtomicBool::new(false));
    let animating = state.lock().ok().map(|s| s.animating.clone()).unwrap_or_default();
    if let Ok(mut s) = state.lock() {
        s.side = Some(side.clone());
        s.stop = Some(stop.clone());
    }
    // 贴上也广播一次：前端靠它记住"这次贴的是哪一边"（下次启动还原用），
    // 方向是 Rust 按距离挑出来的，前端本来并不知道，只有这里能告诉它
    let _ = app.emit("dock-changed", json!({ "side": side.clone() }));

    let app2 = app.clone();
    let win = window.clone();
    let side2 = side.clone();
    thread::spawn(move || {
        dock_loop(
            &app2,
            &win,
            &side2,
            (hidden_x, hidden_y),
            (peek_x, peek_y),
            stop,
            animating,
        );
    });
    Ok(())
}

/// 窗口中心离哪条屏缘最近就贴哪条。
///
/// 底部不算候选：贴底会压住 Windows 任务栏，员工还要点别处。
/// 三边距离相等时取前面的（left），保证结果是确定的。
fn nearest_side(
    cx: f64,
    cy: f64,
    mpos: &PhysicalPosition<i32>,
    msize: &PhysicalSize<u32>,
) -> &'static str {
    let candidates = [
        ("left", cx - mpos.x as f64),
        ("right", (mpos.x + msize.width as i32) as f64 - cx),
        ("top", cy - mpos.y as f64),
    ];
    candidates
        .iter()
        .fold(None, |best: Option<(&str, f64)>, cur| match best {
            Some(b) if b.1 <= cur.1 => Some(b),
            _ => Some(*cur),
        })
        .map(|(s, _)| s)
        .unwrap_or("right")
}

/// 主窗贴到"离得最近的那一条屏缘"。
///
/// 贴哪一边不该由员工在设置里选——窗口在哪条边就贴哪条。
/// 手动拖到 24px 内松手走 check_auto_dock（有阈值判断），点主窗上的贴边按钮走这里
/// （窗口可能停在屏幕中间，没有"最近的屏缘"概念，就按窗口中心到各边的距离挑）。
#[tauri::command]
fn dock_main_nearest(app: AppHandle) -> Result<(), String> {
    let Some(main) = app.get_webview_window("main") else {
        return Ok(());
    };
    let monitor = main
        .current_monitor()
        .map_err(|e| e.to_string())?
        .ok_or("找不到窗口所在的显示器")?;
    let pos = main.outer_position().map_err(|e| e.to_string())?;
    let size = main.outer_size().map_err(|e| e.to_string())?;

    let cx = pos.x as f64 + size.width as f64 / 2.0;
    let cy = pos.y as f64 + size.height as f64 / 2.0;
    let side = nearest_side(cx, cy, monitor.position(), monitor.size());
    dock_window(app, main, side.to_string())
}

/// 主窗贴边开关：空串 = 取消贴边。设置页改贴边方向也走这里
/// （命令操作的是主窗，不是调用者所在的窗口）。
#[tauri::command]
async fn set_main_dock(app: AppHandle, side: String) -> Result<(), String> {
    let Some(main) = app.get_webview_window("main") else {
        return Ok(());
    };
    if side.is_empty() {
        return undock_window(app, main).await;
    }
    dock_window(app, main, side)
}

#[tauri::command]
async fn undock_window(app: AppHandle, window: WebviewWindow) -> Result<(), String> {
    let state = app.state::<Mutex<DockState>>();
    let side = state.lock().ok().and_then(|s| s.side.clone());
    stop_dock_thread(&state);
    if let Ok(mut s) = state.lock() {
        s.last_undock = Some(Instant::now());
    }

    // 从当前位滑到完全可见位（按原来的贴边方向），带动画
    if let Some(side) = side {
        if let (Ok(wsize), Ok(pos)) = (window.outer_size(), window.outer_position()) {
            if let Ok(Some(monitor)) = window.current_monitor() {
                let mpos = monitor.position();
                let msize = monitor.size();
                let (peek_x, peek_y) = match side.as_str() {
                    "left" => (mpos.x, pos.y),
                    "right" => (mpos.x + msize.width as i32 - wsize.width as i32, pos.y),
                    _ => (pos.x, mpos.y),
                };
                let animating = state.lock().ok().map(|s| s.animating.clone()).unwrap_or_default();
                slide_window_blocking(
                    &window,
                    (pos.x, pos.y),
                    (peek_x, peek_y),
                    &animating,
                );
            }
        }
    }
    let _ = app.emit("dock-changed", json!({ "side": null }));
    Ok(())
}

/// 拖拽结束后的自动贴边判定（前端监听 tauri://move，防抖后调用）。
/// 已贴边 / 刚取消贴边 / 最大化 都不判；取最靠近且 24px 内的一缘贴上。
#[tauri::command]
fn check_auto_dock(app: AppHandle, window: WebviewWindow) -> Result<(), String> {
    // 自动贴边只服务于主窗：记录窗 / 设置窗被吸到屏边藏成一条窄缝后，
    // 窗里的按钮就再也点不到了（前端也已只在主窗挂 tauri://move，这里是兜底）。
    if window.label() != "main" {
        return Ok(());
    }
    if window.is_maximized().unwrap_or(false) {
        return Ok(());
    }
    let state = app.state::<Mutex<DockState>>();
    {
        let s = state.lock().map_err(|_| "状态锁异常")?;
        if s.side.is_some() {
            return Ok(()); // 已经贴着
        }
        if let Some(t) = s.last_undock {
            if t.elapsed().as_millis() < UNDOCK_GRACE_MS {
                return Ok(()); // 刚拉回来，别立刻吸回去
            }
        }
    }

    let Some(monitor) = window.current_monitor().map_err(|e| e.to_string())? else {
        return Ok(());
    };
    let pos = window.outer_position().map_err(|e| e.to_string())?;
    let size = window.outer_size().map_err(|e| e.to_string())?;
    let mpos = monitor.position();
    let msize = monitor.size();

    let dist_left = pos.x - mpos.x;
    let dist_right = mpos.x + msize.width as i32 - (pos.x + size.width as i32);
    let dist_top = pos.y - mpos.y;

    let mut best: Option<(&str, i32)> = None;
    for (side, dist) in [("left", dist_left), ("right", dist_right), ("top", dist_top)] {
        if dist <= AUTO_DOCK_EDGE_PX && (best.is_none() || dist < best.unwrap().1) {
            best = Some((side, dist));
        }
    }
    if let Some((side, _)) = best {
        dock_window(app, window, side.to_string())?;
    }
    Ok(())
}

/// 窗口位移动画：150ms 缓出（ease-out cubic）。
/// stop 被置位时立刻收手，不硬跳到目标位——用户正在拖窗。
fn slide_window(
    window: &WebviewWindow,
    from: (i32, i32),
    to: (i32, i32),
    animating: Arc<AtomicBool>,
    stop: Arc<AtomicBool>,
) {
    animating.store(true, Ordering::Relaxed);
    let window = window.clone();
    thread::spawn(move || {
        let steps = 10u32;
        for i in 1..=steps {
            if stop.load(Ordering::Relaxed) {
                break;
            }
            let t = i as f64 / steps as f64;
            let e = 1.0 - (1.0 - t).powi(3);
            let x = from.0 + ((to.0 - from.0) as f64 * e).round() as i32;
            let y = from.1 + ((to.1 - from.1) as f64 * e).round() as i32;
            let _ = window.set_position(Position::Physical(PhysicalPosition::new(x, y)));
            thread::sleep(Duration::from_millis(SLIDE_MS / steps as u64));
        }
        if !stop.load(Ordering::Relaxed) {
            let _ = window.set_position(Position::Physical(PhysicalPosition::new(to.0, to.1)));
        }
        animating.store(false, Ordering::Relaxed);
    });
}

/// 取消贴边时使用：调用方必须等窗口中位站稳后再做 resize，
/// 否则后台动画会用旧尺寸/旧目标继续拖动刚切完模式的新窗口。
fn slide_window_blocking(
    window: &WebviewWindow,
    from: (i32, i32),
    to: (i32, i32),
    animating: &Arc<AtomicBool>,
) {
    animating.store(true, Ordering::Relaxed);
    let steps = 10u32;
    for i in 1..=steps {
        let t = i as f64 / steps as f64;
        let e = 1.0 - (1.0 - t).powi(3);
        let x = from.0 + ((to.0 - from.0) as f64 * e).round() as i32;
        let y = from.1 + ((to.1 - from.1) as f64 * e).round() as i32;
        let _ = window.set_position(Position::Physical(PhysicalPosition::new(x, y)));
        thread::sleep(Duration::from_millis(SLIDE_MS / steps as u64));
    }
    let _ = window.set_position(Position::Physical(PhysicalPosition::new(to.0, to.1)));
    animating.store(false, Ordering::Relaxed);
}

fn dock_loop(
    app: &AppHandle,
    window: &WebviewWindow,
    side: &str,
    hidden: (i32, i32),
    peek: (i32, i32),
    stop: Arc<AtomicBool>,
    animating: Arc<AtomicBool>,
) {
    let mut outside_since: Option<Instant> = None;
    while !stop.load(Ordering::Relaxed) {
        thread::sleep(Duration::from_millis(POLL_INTERVAL_MS));
        if stop.load(Ordering::Relaxed) {
            return;
        }

        // 生成中不自动缩回：员工要盯着进度条，窗口缩走等于看不见了
        let busy = app
            .try_state::<BusyFlag>()
            .and_then(|s| s.0.lock().ok().map(|g| *g))
            .unwrap_or(false);

        let Ok(cursor) = app.cursor_position() else { continue };
        let Ok(wpos) = window.outer_position() else { continue };
        let Ok(wsize) = window.outer_size() else { continue };

        // 动画进行中：位置既不在隐藏位也不在唤出位，跳过判定
        if animating.load(Ordering::Relaxed) {
            outside_since = None;
            continue;
        }

        // 用户拖动了窗口（既不在隐藏位也不在唤出位）→ 视为取消贴边
        let at_hidden = (wpos.x - hidden.0).abs() < 4 && (wpos.y - hidden.1).abs() < 8;
        let at_peek = (wpos.x - peek.0).abs() < 4 && (wpos.y - peek.1).abs() < 8;
        if !at_hidden && !at_peek {
            stop_dock_thread(&app.state::<Mutex<DockState>>());
            let _ = app.emit("dock-changed", json!({ "side": null }));
            return;
        }

        if at_hidden {
            // 鼠标碰到露出的窄条 → 滑出
            let in_show_zone = match side {
                "left" => {
                    cursor.y >= hidden.1 as f64 - EDGE_SLACK_PX
                        && cursor.y <= (hidden.1 + wsize.height as i32) as f64 + EDGE_SLACK_PX
                        && cursor.x <= (hidden.0 + wsize.width as i32 + DOCK_STRIP_PX) as f64
                            + EDGE_SLACK_PX
                }
                "right" => {
                    cursor.y >= hidden.1 as f64 - EDGE_SLACK_PX
                        && cursor.y <= (hidden.1 + wsize.height as i32) as f64 + EDGE_SLACK_PX
                        && cursor.x >= hidden.0 as f64 - EDGE_SLACK_PX
                }
                _ => {
                    // 上缘：横向落在窗口范围内、纵向碰到顶部窄条
                    cursor.x >= hidden.0 as f64 - EDGE_SLACK_PX
                        && cursor.x <= (hidden.0 + wsize.width as i32) as f64 + EDGE_SLACK_PX
                        && cursor.y <= (hidden.1 + wsize.height as i32 + DOCK_STRIP_PX) as f64
                            + EDGE_SLACK_PX
                }
            };
            if in_show_zone {
                let win2 = window.clone();
                let stop2 = stop.clone();
                let anim2 = animating.clone();
                thread::spawn(move || slide_window(&win2, (wpos.x, wpos.y), peek, anim2, stop2));
                outside_since = None;
            }
        } else {
            // 唤出状态：鼠标离开窗口超过防抖时长 → 缩回
            let inside_window = cursor.x >= wpos.x as f64
                && cursor.x <= (wpos.x + wsize.width as i32) as f64
                && cursor.y >= wpos.y as f64
                && cursor.y <= (wpos.y + wsize.height as i32) as f64;
            if inside_window {
                outside_since = None;
            } else if !busy {
                let since = *outside_since.get_or_insert(Instant::now());
                if since.elapsed() >= Duration::from_millis(HIDE_DEBOUNCE_MS) {
                    let win2 = window.clone();
                    let stop2 = stop.clone();
                    let anim2 = animating.clone();
                    thread::spawn(move || slide_window(&win2, (wpos.x, wpos.y), hidden, anim2, stop2));
                    outside_since = None;
                }
            }
        }
    }
}

// ==================== 多窗口工厂：记录窗 / 设置窗 ====================

/// 打开（或聚焦）辅助窗口。主窗会临时让出置顶——辅助窗是要操作的，
/// 被迷你窗压住没法用；辅助窗关闭时按 TopPref 恢复。
///
/// **必须是 async**：同步命令由 Tauri 在主线程执行，而 `build()` 要等主线程的
/// 消息循环把 WebView2 控制器创建完——主线程被自己堵住就会死锁：窗口只建出
/// HWND 却不显示，之后主窗所有 invoke（置顶/记录/设置）全部没响应。
/// 这正是员工看到的"有些按钮点了没反应"。async 让它在运行时线程上等，主线程
/// 正常泵消息，窗口才能起来。
#[tauri::command]
async fn open_aux_window(app: AppHandle, kind: String, x: i32, y: i32) -> Result<(), String> {
    open_aux_impl(&app, &kind, x, y)
}

/// 新建和复用提示窗时都按来源窗口所在屏幕和所选位置摆放。
fn position_notice(source: &WebviewWindow, win: &WebviewWindow, position: Option<&str>) -> Result<(), String> {
    let Some(screen) = source.current_monitor().ok().flatten().or_else(|| source.primary_monitor().ok().flatten()) else {
        return win.center().map_err(|e| e.to_string());
    };
    let (origin, size) = match position {
        Some("top" | "bottom_right") => (&screen.work_area().position, &screen.work_area().size),
        _ => (screen.position(), screen.size()),
    };
    let scale = screen.scale_factor();
    let w = ((360. * scale).round() as u32).min(size.width);
    let h = ((120. * scale).round() as u32).min(size.height);
    let (dx, dy) = notice_offset(position, size.width - w, size.height - h);
    let pos = PhysicalPosition::new(origin.x + dx as i32, origin.y + dy as i32);
    win.set_position(pos).map_err(|e| e.to_string())?;
    win.set_size(PhysicalSize::new(w, h)).map_err(|e| e.to_string())
}

fn notice_offset(position: Option<&str>, x: u32, y: u32) -> (u32, u32) {
    match position {
        Some("top") => (x / 2, y.min(32)),
        Some("bottom_right") => (x.saturating_sub(24), y.saturating_sub(24)),
        _ => (x / 2, y / 2),
    }
}

#[tauri::command]
async fn show_success_notice(app: AppHandle, window: WebviewWindow, name: String, kind: String, light: bool, duration_ms: Option<u64>, position: Option<String>) -> Result<(), String> {
    // 设置窗仅能预览固定示例，真实投稿结果仍只能由主窗显示。
    let (name, kind) = match window.label() {
        "main" => (name, kind),
        "settings" => ("张三（预览）".to_string(), "synced".to_string()),
        _ => return Err("仅主窗和设置预览可显示生成提示".into()),
    };
    let kind = match kind.as_str() {
        "saved" | "synced" | "queued" | "duplicate" | "dead" | "unsynced" => kind,
        _ => return Err("未知生成结果".into()),
    };
    let theme = if light { "light" } else { "dark" };
    let duration_ms = duration_ms.unwrap_or(3800).clamp(1500, 10000);
    let payload = json!({ "name": name.trim(), "kind": kind, "theme": theme, "durationMs": duration_ms });

    if let Some(win) = app.get_webview_window("success-notice") {
        position_notice(&window, &win, position.as_deref())?;
        win.show().map_err(|e| e.to_string())?;
        let _ = win.set_always_on_top(true);
        // 先显示窗口再发数据：复用中的提示窗若正隐藏或切换内容，先挂监听更稳。
        win.emit("success-notice-data", payload).map_err(|e| e.to_string())?;
        return Ok(());
    }

    // URL 查询参数只由不含保留字符的短文本组成。百分号编码按 UTF-8 字节处理，
    // 不引入额外 crate，也能正确传递中文姓名。
    let encoded_name = percent_encode_query(name.trim());
    let encoded_kind = percent_encode_query(&kind);
    let url = WebviewUrl::App(PathBuf::from(format!(
        "index.html#/success?name={encoded_name}&kind={encoded_kind}&theme={theme}&durationMs={duration_ms}"
    )));
    let win = WebviewWindowBuilder::new(&app, "success-notice", url)
        .title("投稿结果")
        .inner_size(360.0, 120.0)
        .focused(false)
        .focusable(false)
        .resizable(false)
        .decorations(false)
        // 与主窗口一致，避免 Windows 为无标题栏窗口的阴影预留左右和底部边框。
        .shadow(false)
        .skip_taskbar(true)
        .always_on_top(true)
        .visible(false)
        .build()
        .map_err(|e| e.to_string())?;
    #[cfg(windows)]
    corners::install(&win);
    if position_notice(&window, &win, position.as_deref()).is_err() { let _ = win.center(); }
    if let Err(e) = win.show() {
        let _ = win.destroy();
        return Err(e.to_string());
    }
    Ok(())
}

fn percent_encode_query(value: &str) -> String {
    let mut encoded = String::new();
    for byte in value.as_bytes() {
        if byte.is_ascii_alphanumeric() || matches!(*byte, b'-' | b'_' | b'.' | b'~') {
            encoded.push(*byte as char);
        } else {
            encoded.push_str(&format!("%{byte:02X}"));
        }
    }
    encoded
}

/// 弹系统「选择文件夹」对话框，返回选中的绝对路径；取消返回 None。
///
/// **必须是 async**：同步命令跑在主线程，rfd 的模态循环会一直占着主线程，
/// 和开辅助窗那次死锁同源。挂到调用它的窗口上，避免对话框被应用挡在后面。
#[tauri::command]
async fn pick_folder(
    window: WebviewWindow,
    title: String,
    initial: String,
) -> Result<Option<String>, String> {
    let mut dialog = rfd::FileDialog::new().set_parent(&window);
    if !title.trim().is_empty() {
        dialog = dialog.set_title(title.trim());
    }
    let start = initial.trim();
    if !start.is_empty() {
        let p = std::path::PathBuf::from(start);
        if p.is_dir() {
            dialog = dialog.set_directory(&p);
        }
    }
    Ok(dialog.pick_folder().map(|p| p.to_string_lossy().to_string()))
}

#[tauri::command]
async fn pick_photoshop(window: WebviewWindow) -> Result<Option<String>, String> {
    let file = rfd::FileDialog::new()
        .set_parent(&window)
        .set_title("选择 Photoshop.exe")
        .add_filter("Photoshop", &["exe"])
        .pick_file();
    let Some(path) = file else { return Ok(None) };
    if !path.file_name().and_then(|s| s.to_str()).is_some_and(|s| s.eq_ignore_ascii_case("Photoshop.exe")) {
        return Err("请选择 Photoshop.exe".into());
    }
    Ok(Some(path.to_string_lossy().to_string()))
}

fn open_aux_impl(app: &AppHandle, kind: &str, x: i32, y: i32) -> Result<(), String> {
    // 辅助窗固定导航和操作栏，长列表在内容区滚动。
    let (label, title, w, h) = match kind {
        "history" => ("history", "我的录用记录", 840.0, 640.0),
        "settings" => ("settings", "设置", 620.0, 480.0),
        _ => return Err("kind 只能是 history 或 settings".into()),
    };
    let index = aux_index(kind).ok_or_else(|| "kind 只能是 history 或 settings".to_string())?;
    if AUX_OPENING[index]
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        // 同一种窗口已经在创建：重复点击直接丢弃，创建完成后自然会显示并聚焦。
        return Ok(());
    }
    let _opening = AuxOpeningGuard(index);
    if let Some(win) = app.get_webview_window(label) {
        yield_main_top(app);
        // 已创建的辅助窗也必须重新校验坐标。窗口可能在显示器拔出、
        // 分辨率/DPI 变化后落到屏幕外；只调用 show() 会把这个坏位置永久复用。
        if x != -1 || y != -1 {
            let _ = restore_rect_checked(&win, x, y);
        } else {
            rescue_if_offscreen(app, &win);
        }
        let _ = win.unminimize();
        if let Err(e) = win.show() {
            restore_main_top_if_no_other_aux(app, label);
            return Err(e.to_string());
        }
        // 窗口已经显示成功时，聚焦失败不应反过来伪装成“窗口打开失败”。
        let _ = win.set_focus();
        return Ok(());
    }

    yield_main_top(app);

    let url = WebviewUrl::App(PathBuf::from(format!("index.html#/{kind}")));
    let builder = WebviewWindowBuilder::new(app, label, url)
        .title(title)
        .inner_size(w, h)
        .min_inner_size(560.0, 440.0)
        .disable_drag_drop_handler()
        .decorations(true)
        .skip_taskbar(true)
        .visible(false);
    let win = match builder.build() {
        Ok(win) => win,
        Err(e) => {
            restore_main_top_if_no_other_aux(app, kind);
            return Err(e.to_string());
        }
    };
    #[cfg(windows)]
    corners::install(&win);

    if x != -1 || y != -1 {
        let _ = restore_rect_checked(&win, x, y);
    } else {
        let _ = win.center();
    }
    if let Err(e) = win.show() {
        let _ = win.destroy();
        restore_main_top_if_no_other_aux(app, label);
        return Err(e.to_string());
    }
    let _ = win.set_focus();
    Ok(())
}

// ==================== 托盘 ====================

fn toggle_main_window(app: &AppHandle) {
    if let Some(main) = app.get_webview_window("main") {
        let minimized = main.is_minimized().unwrap_or(false);
        let visible = main.is_visible().unwrap_or(false);
        if toggle_should_hide(minimized, visible) {
            let _ = main.hide();
        } else {
            rescue_if_offscreen(app, &main);
            for step in show_steps(minimized, visible) {
                let _ = match step {
                    ShowStep::Unminimize => main.unminimize(),
                    ShowStep::Show => main.show(),
                    ShowStep::Focus => main.set_focus(),
                };
            }
        }
    }
}

/// 最小化窗口在 Windows 上仍可能报告 visible=true；这时托盘操作必须是"还原并聚焦"，
/// 不能按可见状态直接隐藏，否则员工点一次托盘反而找不到窗口。
fn toggle_should_hide(minimized: bool, visible: bool) -> bool {
    visible && !minimized
}

/// 把主窗"拿给员工看"要做哪几步。
///
/// 抽成纯函数是因为窗口操作在测试里跑不起来（需要真窗口），而这几步的**顺序
/// 与"绝不隐藏"**才是要紧的地方：先还原再显示，最后一定聚焦。
#[derive(Debug, PartialEq, Eq)]
enum ShowStep {
    Unminimize,
    Show,
    Focus,
}

fn show_steps(minimized: bool, visible: bool) -> Vec<ShowStep> {
    let mut steps = Vec::new();
    if minimized {
        steps.push(ShowStep::Unminimize);
    }
    if !visible {
        steps.push(ShowStep::Show);
    }
    // 已经显示着也要聚焦：窗口可能被别的程序压在下面，
    // 员工双击图标就是想让它到前面来
    steps.push(ShowStep::Focus);
    steps
}

/// 显示并聚焦主窗。**永远不隐藏。**
///
/// 与 `toggle_main_window` 的区别不是风格问题：双击桌面图标的意思是"把窗口给
/// 我看"。用 toggle 的写法，员工上一次用托盘/快捷键把窗口收起来之后，再双击
/// 图标反而会把它继续藏着——看起来就是"软件点了没反应"，然后再双击一次又
/// 冒出来，来回横跳。托盘菜单里的「显示/隐藏主窗」才该是 toggle 语义。
fn show_main_window(app: &AppHandle) {
    if let Some(main) = app.get_webview_window("main") {
        rescue_if_offscreen(app, &main);
        let steps = show_steps(
            main.is_minimized().unwrap_or(false),
            main.is_visible().unwrap_or(false),
        );
        for step in steps {
            let _ = match step {
                ShowStep::Unminimize => main.unminimize(),
                ShowStep::Show => main.show(),
                ShowStep::Focus => main.set_focus(),
            };
        }
    }
}

/// 员工点任务栏/托盘/双击图标时，窗口可能停在屏幕外（换分辨率、拔副屏后
/// 记忆坐标失效）。显示前先校验：可操作区域不足 48x48 就拉回屏幕中央。
/// 贴边中的主窗只露窄条，属于正常状态，跳过。
fn rescue_if_offscreen(app: &AppHandle, win: &WebviewWindow) {
    if win.label() == "main" {
        if let Some(state) = app.try_state::<Mutex<DockState>>() {
            if state.lock().map(|s| s.side.is_some()).unwrap_or(false) {
                return;
            }
        }
    }
    let (Ok(pos), Ok(size), Ok(screens)) =
        (win.outer_position(), win.outer_size(), win.available_monitors())
    else {
        return;
    };
    if screens.iter().any(|m| usable_on_screen(pos, size, *m.position(), *m.size())) {
        return;
    }
    let _ = win.center();
}

fn build_tray(app: &AppHandle) -> tauri::Result<()> {
    let menu = Menu::with_items(
        app,
        &[
            &MenuItem::with_id(app, "toggle", "显示/隐藏主窗", true, None::<&str>)?,
            &MenuItem::with_id(app, "history", "打开我的录用记录", true, None::<&str>)?,
            &MenuItem::with_id(app, "settings", "打开设置", true, None::<&str>)?,
            &MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?,
        ],
    )?;
    // 没有图标就不建托盘（宁缺勿崩）：托盘只是便利入口，不能因为它挡住启动
    let Some(icon) = app.default_window_icon().cloned() else {
        eprintln!("缺少应用图标，跳过托盘创建");
        return Ok(());
    };

    let tray = TrayIconBuilder::new()
        .icon(icon)
        .tooltip("期刊录用助手")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "toggle" => toggle_main_window(app),
            // 托盘菜单回调也在主线程：开窗同样要挪到别的线程，否则会和
            // open_aux_window 一样把主线程卡在 WebView2 创建上
            "history" => {
                let app = app.clone();
                thread::spawn(move || {
                    let _ = open_aux_impl(&app, "history", -1, -1);
                });
            }
            "settings" => {
                let app = app.clone();
                thread::spawn(move || {
                    let _ = open_aux_impl(&app, "settings", -1, -1);
                });
            }
            "quit" => {
                request_app_exit(app, false);
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                toggle_main_window(tray.app_handle());
            }
        })
        .build(app)?;

    if let Some(state) = app.try_state::<TrayHandle>() {
        if let Ok(mut guard) = state.0.lock() {
            *guard = Some(tray);
        }
    }
    Ok(())
}

/// 托盘气泡文案：今日进度 + 待补传，员工不开窗也知道状态
#[tauri::command]
fn set_tray_tooltip(app: AppHandle, text: String) -> Result<(), String> {
    // State 借用要绑在局部变量上：直接链式返回会让 guard 悬垂
    let state = app.try_state::<TrayHandle>();
    let guard = match state.as_ref().map(|s| s.0.lock()) {
        Some(Ok(g)) => g,
        _ => return Ok(()),
    };
    if let Some(tray) = guard.as_ref() {
        let _ = tray.set_tooltip(Some(&text));
    }
    Ok(())
}

// ==================== 跨窗口事件总线 ====================

/// 前端调它广播事件（生成完成、配置变更），Rust 转发给所有窗口
#[tauri::command]
fn broadcast_event(app: AppHandle, name: String, payload: serde_json::Value) {
    let _ = app.emit(&name, payload);
}

// ==================== 单实例 ====================

/// 首实例监听双开通知：第二个实例连上发 "show"，这里把主窗拿给员工看
fn spawn_instance_listener(app: &AppHandle) {
    let Some(listener) = INSTANCE_LISTENER.get() else {
        return;
    };
    let Ok(listener) = listener.try_clone() else {
        return;
    };
    let app2 = app.clone();
    thread::spawn(move || {
        for stream in listener.incoming() {
            if let Ok(mut stream) = stream {
                if !instance::accept_show(&mut stream).unwrap_or(false) {
                    continue;
                }
                // 只能是"显示"，不能是 toggle：双击图标时窗口若正好是显示的，
                // toggle 会把它藏起来，员工看到的是"点了没反应"
                show_main_window(&app2);
            }
        }
    });
}

// ==================== sidecar 生命周期：启动 + 监督重启 ====================

/// sidecar 退出后的重启退避：起步 1s，连续崩溃/启动失败翻倍，封顶 60s。
const SIDECAR_RESTART_MIN_MS: u64 = 1_000;
const SIDECAR_RESTART_MAX_MS: u64 = 60_000;
/// 监督线程轮询子进程状态的间隔
const SIDECAR_POLL_MS: u64 = 500;
/// 跑满这个时长才算"稳定启动"，退出后重置退避；短于此视为崩溃循环
const SIDECAR_STABLE_MS: u64 = 10_000;

/// 起一次 sidecar。失败返回 None，原因已经写进日志。
fn spawn_sidecar(app: &AppHandle) -> Option<Child> {
    let mut cmd = match resolve_sidecar(app) {
        Some(cmd) => cmd,
        None => {
            eprintln!("未找到 sidecar，请确认已打包或设置 PSLUYONG_SIDECAR_EXE");
            return None;
        }
    };
    match cmd.spawn() {
        Ok(child) => {
            println!("sidecar 已启动，pid={}", child.id());
            // 入 job：Tauri 被强杀时由内核把 sidecar 与它后来的 worker
            // 一起收走。失败只警告——看门狗才是主路径，兜底不该拦启动。
            if let Err(e) = win_job::guard(&child) {
                eprintln!("sidecar 未能加入 job 对象（兜底降级为父进程看门狗）: {e}");
            }
            Some(child)
        }
        Err(e) => {
            eprintln!("sidecar 启动失败: {e}");
            None
        }
    }
}

fn sidecar_stopping(app: &AppHandle) -> bool {
    app.try_state::<SidecarStopping>()
        .map(|s| s.0.load(Ordering::SeqCst))
        .unwrap_or(false)
}

/// sidecar 监督线程：运行中意外退出（崩溃、被任务管理器结束、被安全软件拦掉）
/// 后自动拉起，员工不必自己重启软件。
///
/// 只在应用真正退出（`SidecarStopping` 置位）时结束；启动阶段失败也走同一条
/// 退避路径，避免打包异常时每 500ms 刷一条日志。
fn spawn_sidecar_supervisor(app: AppHandle) {
    thread::spawn(move || {
        let mut backoff = SIDECAR_RESTART_MIN_MS;
        let mut spawned_at: Option<Instant> = None;
        loop {
            if sidecar_stopping(&app) {
                return;
            }

            // 子进程是否已退出/不存在。None 也算"需要拉起"——首次启动失败时
            // 监督线程就是唯一的补救路径。
            let mut exited = false;
            if let Some(state) = app.try_state::<Sidecar>() {
                if let Ok(mut guard) = state.0.lock() {
                    match guard.as_mut() {
                        Some(child) => match child.try_wait() {
                            Ok(Some(status)) => {
                                println!("sidecar 已退出（{status}），准备自动重启");
                                *guard = None;
                                exited = true;
                            }
                            Ok(None) => {}
                            Err(e) => {
                                eprintln!("sidecar 状态检查失败（{e}），准备自动重启");
                                let _ = child.kill();
                                let _ = child.wait();
                                *guard = None;
                                exited = true;
                            }
                        },
                        None => exited = true,
                    }
                }
            }

            if !exited {
                thread::sleep(Duration::from_millis(SIDECAR_POLL_MS));
                continue;
            }

            // 跑够 10s 才算稳定；否则是崩溃循环，退避翻倍，别把 CPU 打满
            if let Some(t) = spawned_at.take() {
                backoff = if t.elapsed().as_millis() as u64 >= SIDECAR_STABLE_MS {
                    SIDECAR_RESTART_MIN_MS
                } else {
                    (backoff * 2).min(SIDECAR_RESTART_MAX_MS)
                };
            }

            // 退避等待期间分段检查退出标志，避免和应用退出抢时间
            let deadline = Instant::now() + Duration::from_millis(backoff);
            while Instant::now() < deadline {
                if sidecar_stopping(&app) {
                    return;
                }
                thread::sleep(Duration::from_millis(100));
            }
            if sidecar_stopping(&app) {
                return;
            }

            let child = spawn_sidecar(&app);
            if child.is_some() {
                spawned_at = Some(Instant::now());
            } else {
                backoff = (backoff * 2).min(SIDECAR_RESTART_MAX_MS);
            }
            if let Some(state) = app.try_state::<Sidecar>() {
                if let Ok(mut guard) = state.0.lock() {
                    *guard = child;
                }
            }
        }
    });
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    // 单实例：先占端口。占不上就尝试通知首实例后退出；
    // 端口被别的程序占用时（连不上）当首实例照常运行。
    match TcpListener::bind(INSTANCE_PORT) {
        Ok(listener) => {
            let _ = INSTANCE_LISTENER.set(listener);
        }
        Err(err) => {
            if instance::notify(INSTANCE_PORT).unwrap_or(false) {
                return;
            }
            eprintln!("单实例端口 {INSTANCE_PORT} 不可用，未确认已有实例，继续启动：{err}");
        }
    }

    tauri::Builder::default()
        .setup(|app| {
            let handle = app.handle().clone();
            #[cfg(windows)]
            if let Some(main) = app.get_webview_window("main") {
                corners::install(&main);
            }
            spawn_instance_listener(&handle);
            // 首次启动失败不再只是打一行日志：监督线程会按退避一直重试
            let child = spawn_sidecar(&handle);
            app.manage(Sidecar(Mutex::new(child)));
            app.manage(SidecarStopping(AtomicBool::new(false)));
            app.manage(Mutex::new(DockState::default()));
            app.manage(BusyFlag::default());
            app.manage(SettingsDirty::default());
            app.manage(TopPref::default());
            app.manage(CloseToTray(Mutex::new(true)));
            app.manage(TrayHandle::default());

            // 托盘失败只记日志：没有托盘也还能用主窗，不该让启动直接失败
            if let Err(e) = build_tray(&handle) {
                eprintln!("托盘创建失败: {e}");
            }
            // 监督线程：sidecar 运行中意外退出后自动拉起
            spawn_sidecar_supervisor(handle.clone());
            watch_displays(handle.clone());
            Ok(())
        })
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                let label = window.label();
                if label == "main" {
                    let busy = window
                        .state::<BusyFlag>()
                        .0
                        .lock()
                        .map(|guard| *guard)
                        .unwrap_or(false);
                    let close_to_tray = window
                        .state::<CloseToTray>()
                        .0
                        .lock()
                        .map(|guard| *guard)
                        .unwrap_or(true);
                    let settings_dirty = window
                        .app_handle()
                        .get_webview_window("settings")
                        .is_some()
                        && window
                            .state::<SettingsDirty>()
                            .0
                            .lock()
                            .map(|guard| *guard)
                            .unwrap_or(false);
                    match main_close_action(busy, close_to_tray, settings_dirty) {
                        MainCloseAction::HideToTray => {
                            api.prevent_close();
                            let _ = window.hide();
                        }
                        MainCloseAction::ConfirmBusy
                        | MainCloseAction::ConfirmSettingsDirty
                        | MainCloseAction::Exit => {
                            api.prevent_close();
                            request_app_exit(window.app_handle(), false);
                        }
                    }
                } else if label == "settings" || label == "history" {
                    // 设置窗有未保存改动：拦下来交给前端确认，避免误点丢失编辑
                    if label == "settings" {
                        let dirty = window
                            .state::<SettingsDirty>()
                            .0
                            .lock()
                            .map(|guard| *guard)
                            .unwrap_or(false);
                        if dirty {
                            api.prevent_close();
                            let _ = window.emit("close-requested-while-settings-dirty", ());
                            return;
                        }
                    }
                    // 最后一个辅助窗关闭后才恢复主窗置顶偏好；另一个辅助窗还开着时
                    // 不能让主窗突然盖到它上面。
                    restore_main_top_if_no_other_aux(window.app_handle(), label);
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            set_main_always_on_top,
            set_generating,
            set_settings_dirty,
            force_close,
            get_window_rect,
            restore_window_rect,
            dock_window,
            undock_window,
            set_main_dock,
            dock_main_nearest,
            check_auto_dock,
            open_aux_window,
            show_success_notice,
            pick_folder,
            pick_photoshop,
            set_main_height,
            set_main_mode,
            window_action,
            set_close_to_tray,
            set_tray_tooltip,
            broadcast_event
        ])
        .build(tauri::generate_context!())
        .expect("Tauri 初始化失败")
        .run(|app_handle, event| {
            if let tauri::RunEvent::ExitRequested { .. } = event {
                // 先置退出标志，监督线程才不会在 kill 之后又拉起一个新的
                if let Some(stopping) = app_handle.try_state::<SidecarStopping>() {
                    stopping.0.store(true, Ordering::SeqCst);
                }
                if let Some(state) = app_handle.try_state::<Sidecar>() {
                    if let Ok(mut guard) = state.0.lock() {
                        if let Some(mut child) = guard.take() {
                            // 必须显式 kill：否则关窗后 python 还在后台占着 PS 的 COM
                            let _ = child.kill();
                            let _ = child.wait();
                        }
                    }
                }
            }
        });
}

// ==================== 贴边方向的纯函数测试 ====================
// 挑哪条边是"窗口在哪就贴哪"的关键一步：贴错了员工看到的是窗口跑去了另一头，
// 而这玩意儿在 Tauri 里跑起来需要一个真窗口，所以把计算抽成纯函数单独验。
#[cfg(test)]
mod dock_tests {
    use super::*;

    #[test]
    fn 辅助窗打开时只更新置顶偏好() {
        assert!(main_top_effective(true, false));
        assert!(!main_top_effective(true, true));
        assert!(!main_top_effective(false, false));
        assert!(!main_top_effective(false, true));
    }

    #[test]
    fn 辅助窗标签只接受记录和设置() {
        assert_eq!(aux_index("history"), Some(0));
        assert_eq!(aux_index("settings"), Some(1));
        assert_eq!(aux_index("main"), None);
        assert_eq!(aux_index("other"), None);
    }

    #[test]
    fn notices_stay_inside_the_available_area() {
        assert_eq!(notice_offset(None, 1560, 960), (780, 480));
        assert_eq!(notice_offset(Some("top"), 1560, 960), (780, 32));
        assert_eq!(notice_offset(Some("bottom_right"), 1560, 960), (1536, 936));
        assert_eq!(notice_offset(Some("top"), 0, 8), (0, 8));
        assert_eq!(notice_offset(Some("bottom_right"), 8, 0), (0, 0));
    }

    fn monitor(x: i32, y: i32, w: u32, h: u32) -> (PhysicalPosition<i32>, PhysicalSize<u32>) {
        (PhysicalPosition::new(x, y), PhysicalSize::new(w, h))
    }

    #[test]
    fn unplugged_display_and_visible_dock_strip() {
        let (origin, screen) = monitor(0, 0, 1920, 1080);
        let (pos, size) = monitor(-1600, 120, 340, 208);
        assert!(!overlaps_screen(pos, size, origin, screen));
        assert!(overlaps_screen(pos, size, PhysicalPosition::new(-1920, 0), screen));
        assert!(overlaps_screen(PhysicalPosition::new(-339, 120), size, origin, screen));
        assert!(!overlaps_screen(PhysicalPosition::new(0, -208), size, origin, screen));
    }

    #[test]
    fn 残窗只有几像素可见时必须救回() {
        let (origin, screen) = monitor(0, 0, 1600, 1000);
        let (_, size) = monitor(0, 0, 340, 224);
        // 真实事故：记忆坐标来自 2560 宽的旧屏幕，换到 1600 宽后
        // 窗口只剩 3px 露在右缘——任务栏有图标，界面却"打不开"。
        let stranded = PhysicalPosition::new(1597, 310);
        assert!(overlaps_screen(stranded, size, origin, screen));
        assert!(!usable_on_screen(stranded, size, origin, screen));
        // 完全在屏内 / 恰好留足 48px 都算可操作
        assert!(usable_on_screen(PhysicalPosition::new(100, 100), size, origin, screen));
        assert!(usable_on_screen(PhysicalPosition::new(1552, 310), size, origin, screen));
        assert!(!usable_on_screen(PhysicalPosition::new(1553, 310), size, origin, screen));
        // 纵向同理：只露一条横边也要救
        assert!(!usable_on_screen(PhysicalPosition::new(100, 990), size, origin, screen));
    }

    #[test]
    fn 贴到离得最近的那一条边() {
        let (mpos, msize) = monitor(0, 0, 1920, 1080);
        // 窗口中心落在左上区域 → 左
        assert_eq!(nearest_side(120.0, 300.0, &mpos, &msize), "left");
        // 靠右 → 右
        assert_eq!(nearest_side(1800.0, 300.0, &mpos, &msize), "right");
        // 靠上 → 上
        assert_eq!(nearest_side(900.0, 20.0, &mpos, &msize), "top");
        // 屏幕正中（900,540）：距顶 540 < 距左 900 < 距右 1020 → 收上去。
        // 居中时贴顶部比贴左右更安全：左右容易挡住旁边的窗口
        assert_eq!(nearest_side(900.0, 540.0, &mpos, &msize), "top");
    }

    #[test]
    fn 距离相等时结果确定() {
        let (mpos, msize) = monitor(0, 0, 1920, 1080);
        // 窗口中心在屏幕水平中点且偏下：左右距离相等（960），且都比距上近，
        // 这时必须稳定取 left，不能随遍历顺序变来变去
        assert_eq!(nearest_side(960.0, 1000.0, &mpos, &msize), "left");
        assert_eq!(nearest_side(960.0, 1000.0, &mpos, &msize), "left");
    }

    #[test]
    fn 副屏坐标偏移也算对() {
        // 主屏 1920 宽，副屏从左往右排 → 副屏原点 x=1920
        let (mpos, msize) = monitor(1920, 0, 1920, 1080);
        assert_eq!(nearest_side(1950.0, 500.0, &mpos, &msize), "left");
        assert_eq!(nearest_side(3800.0, 500.0, &mpos, &msize), "right");
    }

    #[test]
    fn 底部永远不是候选() {
        let (mpos, msize) = monitor(0, 0, 1920, 1080);
        // 窗口死死贴住底边：贴底会压住 Windows 任务栏，员工还要点别处，
        // 所以只能在左/右/上里挑
        for (cx, cy) in [(960.0, 1070.0), (100.0, 1070.0), (1800.0, 1070.0)] {
            let side = nearest_side(cx, cy, &mpos, &msize);
            assert!(
                side == "left" || side == "right" || side == "top",
                "底部不该成为候选，实际返回 {side}"
            );
        }
    }
}

// ==================== 单实例：第二个实例只许"显示" ====================
// 员工双击桌面图标 = "把窗口给我看"。原来这里复用了托盘的 toggle：
// 窗口正好显示着时，双击图标会把它藏起来，看起来就是"点了没反应"，
// 再双击一次又冒出来，来回横跳。窗口操作要真窗口，所以把步骤抽成纯函数验。
#[cfg(test)]
mod instance_tests {
    use super::*;

    #[test]
    fn 四种可见性组合都以聚焦收尾() {
        for (minimized, visible) in [(false, false), (false, true), (true, false), (true, true)] {
            let steps = show_steps(minimized, visible);
            assert_eq!(
                steps.last(),
                Some(&ShowStep::Focus),
                "minimized={minimized} visible={visible} 的最后一步必须是聚焦"
            );
        }
    }

    #[test]
    fn 已经显示且未最小化时只聚焦不重复show() {
        // 这一条就是 bug 的形状：旧实现走 toggle 分支会去 hide
        assert_eq!(show_steps(false, true), vec![ShowStep::Focus]);
    }

    #[test]
    fn 托盘只在可见且未最小化时隐藏() {
        assert!(toggle_should_hide(false, true));
        assert!(!toggle_should_hide(true, true));
        assert!(!toggle_should_hide(false, false));
        assert!(!toggle_should_hide(true, false));
    }

    #[test]
    fn 最小化时先还原再聚焦() {
        assert_eq!(show_steps(true, true), vec![ShowStep::Unminimize, ShowStep::Focus]);
    }

    #[test]
    fn 藏起来时必须show() {
        assert_eq!(show_steps(false, false), vec![ShowStep::Show, ShowStep::Focus]);
    }

    #[test]
    fn 最小化且不可见时还原_显示_聚焦() {
        assert_eq!(
            show_steps(true, false),
            vec![ShowStep::Unminimize, ShowStep::Show, ShowStep::Focus]
        );
    }

    #[test]
    fn 双开监听器不许调到托盘那个切换() {
        // 别的地方改不回来：这一条盯的是"用错函数"，纯逻辑测试看不出来
        let src = include_str!("lib.rs").replace("\r\n", "\n");
        let bad = format!("toggle_main_window(&{})", "app2");
        assert!(
            !src.contains(&bad),
            "第二个实例必须显示主窗；复用 toggle 会让双击图标把窗口藏起来"
        );
        let good = format!("show_main_window(&{})", "app2");
        assert!(src.contains(&good), "第二个实例应当调用 show_main_window");
    }
}

#[cfg(test)]
mod close_action_tests {
    use super::*;

    #[test]
    fn 关闭主窗先处理生成和未保存设置() {
        assert_eq!(main_close_action(true, true, true), MainCloseAction::HideToTray);
        assert_eq!(main_close_action(false, true, true), MainCloseAction::HideToTray);
        assert_eq!(
            main_close_action(false, false, true),
            MainCloseAction::ConfirmSettingsDirty
        );
        assert_eq!(main_close_action(false, false, false), MainCloseAction::Exit);
        assert_eq!(main_close_action(true, false, true), MainCloseAction::ConfirmBusy);
    }

    #[test]
    fn 主动退出不能绕过设置窗未保存确认() {
        assert_eq!(
            exit_request_action(true, true, false),
            MainCloseAction::ConfirmBusy
        );
        assert_eq!(
            exit_request_action(true, true, true),
            MainCloseAction::ConfirmSettingsDirty
        );
        assert_eq!(
            exit_request_action(false, true, true),
            MainCloseAction::ConfirmSettingsDirty
        );
        assert_eq!(
            exit_request_action(false, false, false),
            MainCloseAction::Exit
        );
    }
}

// ==================== 父进程 pid 必须传下去 ====================
// sidecar 靠这个 pid 判断"我的爹还在不在"。漏传的话它永远不会自己退出：
// Tauri 被强杀后僵尸 sidecar 一直占着 8765，下次启动的新 sidecar 绑不上端口、
// 静默死在 DEVNULL，前端连到的是上一轮那个（busy 永远 true）。
#[cfg(test)]
mod parent_pid_tests {
    use super::*;

    #[test]
    fn 环境变量名与_python_侧一致() {
        // Python: client/sidecar/parent_watch.py 的 PARENT_PID_ENV
        assert_eq!(parent_pid_env().0, "PSLUYONG_PARENT_PID");
    }

    #[test]
    fn pid_是当前进程且合法() {
        let pid: u32 = parent_pid_env().1.parse().expect("pid 必须能解析成数字");
        assert!(pid > 0);
        assert_eq!(pid, std::process::id());
    }

    #[test]
    fn 找_sidecar_的地方必须带上_pid() {
        // "忘了调 tag_parent_pid"是这类接线的典型错法，逻辑测试看不出来。
        // needle 里带上换行和缩进：否则断言文案自己就把 needle 喂给了 contains
        // （踩过一次：文案里写了那句调用，守卫于是永远为真）
        //
        // 还要先统一行尾：这个文件是 CRLF，needle 里写 \n 而磁盘上是 \r\n，
        // contains 永远为假 —— 守卫会一直红（或者反过来永远绿），比没有更糟。
        let src = include_str!("lib.rs").replace("\r\n", "\n");
        let call = format!("\n    {}(&mut cmd);\n", "tag_parent_pid");
        assert!(src.contains(&call), "resolve_sidecar 包装层漏了 pid 传递");
        let wrapper = format!("resolve_sidecar_raw({})?", "app");
        assert!(src.contains(&wrapper), "所有返回路径都要经过同一个包装函数");
    }
}

// ==================== sidecar 必须入 job 对象 ====================
// 父进程看门狗有最多 2 秒的反应窗口，而且 worker（孙进程）还是靠 sidecar 先死
// 才被回收。Tauri 被 TerminateProcess 时，只有内核级的 job 能一次收干净。
// 漏调 guard() 不会让任何逻辑测试变红——它只是悄悄少了一层兜底，所以用源码守卫盯。
#[cfg(test)]
mod child_job_tests {
    #[test]
    fn 启动_sidecar_之后必须把它放进_job() {
        let src = include_str!("lib.rs").replace("\r\n", "\n");
        // 不写死缩进：guard 调用从 setup 挪进了 spawn_sidecar 的 match 分支，
        // 写死缩进的守卫会变成"红在正确的事上"的噪音。只钉接线本身。
        let call = format!("if let Err(e) = {}(&child) {{", "win_job::guard");
        assert!(src.contains(&call), "spawn 之后没有调 win_job::guard，强杀时兜底是空的");
        assert!(src.contains("\nmod win_job;\n"), "模块没声明，guard 编译不进来");
    }

    #[test]
    fn 调试模式必须先于残留的打包_sidecar() {
        let src = include_str!("lib.rs").replace("\r\n", "\n");
        let dev = src.find("if let Some(cmd) = dev_sidecar_command()").expect("缺少开发 sidecar 解析");
        let packaged = src.find("// 3) 打包模式").expect("缺少打包 sidecar 解析");
        assert!(dev < packaged, "调试模式必须先跑当前源码，不能被 target 残留的打包 sidecar 覆盖");
        assert!(
            src.contains("join(\"server.py\").exists()"),
            "开发 sidecar 必须确认源码入口存在"
        );
    }
}
