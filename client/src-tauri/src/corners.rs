//! 原生外框由 Windows 处理，WebView 保持不透明，避免透明窗口的合成开销。
use std::cell::Cell;
use std::ptr::null_mut;
use tauri::{WebviewWindow, WindowEvent};
use windows_sys::Win32::{
    Foundation::{HWND, RECT},
    Graphics::{
        Dwm::{DwmSetWindowAttribute, DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND},
        Gdi::{CreateRoundRectRgn, DeleteObject, SetWindowRgn},
    },
    UI::WindowsAndMessaging::{GetWindowRect, IsIconic, IsZoomed},
};

pub fn install(window: &WebviewWindow) {
    let (Ok(handle), Ok(scale)) = (window.hwnd(), window.scale_factor()) else {
        return;
    };
    let hwnd = handle.0;
    // Windows 11 由 DWM 处理贴靠、最大化、系统阴影和跨屏 DPI 变化。
    let preference = DWMWCP_ROUND;
    let hr = unsafe {
        DwmSetWindowAttribute(
            hwnd,
            DWMWA_WINDOW_CORNER_PREFERENCE as u32,
            std::ptr::addr_of!(preference).cast(),
            std::mem::size_of_val(&preference) as u32,
        )
    };
    // 给带系统标题栏的窗口设置自定义区域会让 Windows 10 露出旧式灰色边框。
    // 不支持原生圆角时，设置和记录窗口继续使用系统外框，只有无框窗口需要裁剪。
    if hr >= 0 || window.is_decorated().unwrap_or(true) {
        return;
    }

    // Windows 10 不支持以上属性。只在窗口大小或缩放变化时更新裁剪区域。
    // 回调随该窗口销毁，不持有 WebviewWindow，避免临时提示窗口循环引用。
    let last = Cell::new(None);
    let scale = Cell::new(scale);
    update_region(hwnd, scale.get(), &last);
    let id = hwnd as isize;
    window.on_window_event(move |event| {
        match event {
            WindowEvent::ScaleFactorChanged { scale_factor, .. } => scale.set(*scale_factor),
            WindowEvent::Resized(_) => (),
            _ => return,
        }
        update_region(id as HWND, scale.get(), &last);
    });
}

type Shape = (i32, i32, i32);

fn shape(width: i32, height: i32, scale: f64, maximized: bool) -> Option<Shape> {
    if maximized || width <= 0 || height <= 0 {
        return None;
    }
    // CreateRoundRectRgn 接受椭圆直径。8 个逻辑像素的半径与系统窗口一致。
    let diameter = (16.0 * scale).round() as i32;
    Some((width, height, diameter.clamp(1, width.min(height))))
}

fn update_region(hwnd: HWND, scale: f64, last: &Cell<Option<Shape>>) {
    // SetWindowRgn 以窗口外框为原点。
    unsafe {
        let mut rect = RECT::default();
        if IsIconic(hwnd) != 0 || GetWindowRect(hwnd, &mut rect) == 0 {
            return;
        }
        let next = shape(
            rect.right - rect.left,
            rect.bottom - rect.top,
            scale,
            IsZoomed(hwnd) != 0,
        );
        if next == last.get() {
            return;
        }
        let region = if let Some((w, h, d)) = next {
            let r = CreateRoundRectRgn(0, 0, w + 1, h + 1, d, d);
            if r.is_null() {
                return;
            }
            r
        } else {
            null_mut()
        };
        // 设置区域会触发窗口消息，先记录新尺寸，防止重复设置。
        let previous = last.replace(next);
        if SetWindowRgn(hwnd, region, 1) == 0 {
            last.set(previous);
            // 成功时区域归系统所有，仅失败时由调用方释放。
            if !region.is_null() {
                DeleteObject(region);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn frameless_windows_do_not_reserve_shadow_borders() {
        let config: tauri::utils::config::Config =
            serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        for window in config.app.windows {
            assert!(
                window.decorations || !window.shadow,
                "{} 的系统阴影会在拖动时露出灰边",
                window.label
            );
        }
    }

    #[test]
    fn clips_native_window_after_resize() {
        use windows_sys::Win32::{
            Graphics::Gdi::{CreateRectRgn, GetWindowRgn, PtInRegion},
            UI::WindowsAndMessaging::{CreateWindowExW, DestroyWindow, MoveWindow, WS_POPUP},
        };
        // 不启动客户端、WebView 或本地服务，使用隐藏的系统窗口检查实际裁剪区域。
        unsafe {
            let hwnd = CreateWindowExW(
                0,
                windows_sys::w!("STATIC"),
                std::ptr::null(),
                WS_POPUP,
                0,
                0,
                340,
                208,
                null_mut(),
                null_mut(),
                null_mut(),
                std::ptr::null(),
            );
            assert!(!hwnd.is_null());
            let last = Cell::new(None);
            for (w, h) in [(340, 208), (132, 36), (840, 640)] {
                assert_ne!(MoveWindow(hwnd, 0, 0, w, h, 0), 0);
                update_region(hwnd, 1., &last);
                let region = CreateRectRgn(0, 0, 0, 0);
                assert_ne!(GetWindowRgn(hwnd, region), 0);
                for x in [0, w - 1] {
                    for y in [0, h - 1] {
                        assert_eq!(PtInRegion(region, x, y), 0);
                    }
                    assert_ne!(PtInRegion(region, x, h / 2), 0);
                }
                assert_ne!(PtInRegion(region, w / 2, h - 1), 0);
                assert_ne!(DeleteObject(region), 0);
            }
            assert_ne!(DestroyWindow(hwnd), 0);
        }
    }

    #[test]
    fn rounded_at_each_dpi_and_window_size() {
        for (scale, diameter) in [(1., 16), (1.25, 20), (1.5, 24), (2., 32)] {
            for (w, h) in [
                (340, 208),
                (300, 164),
                (132, 36),
                (620, 480),
                (840, 640),
                (360, 120),
            ] {
                assert_eq!(shape(w, h, scale, false), Some((w, h, diameter)));
            }
        }
        assert_eq!(shape(20, 12, 2., false), Some((20, 12, 12)));
        assert_eq!(shape(0, 0, 1., false), None);
        assert_eq!(shape(1920, 1080, 1.5, true), None);
    }
}
