import contextlib
import logging
import sys
import time
from pathlib import Path
from typing import List

from . import ps_retry
from .ps_text import match_text as _match_text_impl
from .ps_text import replace_text as _replace_text_impl

logger = logging.getLogger(__name__)

# Windows COM 依赖改为可选导入。
# 模块级硬 import 会让非 Windows 环境（CI、Linux 上的后端容器）无法 import 本包，
# 连不碰 PS 的单元测试都跑不起来。真正调用 connect() 时才校验 COM_AVAILABLE。
_MISSING_COM = (
    f"Photoshop 自动化仅支持 Windows（当前平台: {sys.platform}）。"
    "请确认已安装 pywin32：pip install pywin32"
)
COM_ERROR_MESSAGE = ""
try:
    import pythoncom
    import pywintypes
    import win32com.client  # type: ignore

    COM_AVAILABLE = True
    COM_ERRORS: tuple[type[BaseException], ...] = (pywintypes.com_error,)
except (ImportError, OSError) as exc:
    # pywin32 首次导入要创建 gen_py 缓存，临时目录不可写不能拖垮整个客户端。
    if isinstance(exc, PermissionError):
        COM_ERROR_MESSAGE = "无法初始化 Photoshop 自动化组件，请检查 Windows 临时目录写入权限后重启客户端。"
    elif isinstance(exc, OSError):
        COM_ERROR_MESSAGE = "Photoshop 自动化组件初始化失败，请检查磁盘空间和组件安装后重启客户端。"
    else:
        COM_ERROR_MESSAGE = _MISSING_COM
    logger.warning("Photoshop 自动化组件不可用：%s", exc)
    pythoncom = None  # type: ignore[assignment]
    pywintypes = None  # type: ignore[assignment]
    win32com = None  # type: ignore[assignment]
    COM_AVAILABLE = False

    class _NeverRaisedError(Exception):
        """占位异常：非 Windows 环境没有 COM 错误类型，用它填充 except 元组。"""

    COM_ERRORS = (_NeverRaisedError,)


def ensure_com_available() -> None:
    """在真正发起 COM 调用前校验运行环境。"""
    if not COM_AVAILABLE:
        raise RuntimeError(COM_ERROR_MESSAGE or _MISSING_COM)


class PSConnector:
    """
    Photoshop COM connector and operations.
    """

    def __init__(self) -> None:
        self.app = None
        # 本实例是否已做过 CoInitialize：disconnect 时按它配对 CoUninitialize，
        # 否则每连接一次就漏一次 COM 引用（长跑的 sidecar 会越积越多）。
        self._com_initialized = False
        self._original_dialogs = None

    @staticmethod
    def _connect_failed_message(cold_start: bool) -> str:
        """连不上时给员工的下一步。区分"第一次启动慢"和"真连不上"。"""
        budget = int(ps_retry.budget_for(cold_start))
        if cold_start:
            head = (
                f"Photoshop 没能在 {budget} 秒内启动完成。\n"
                "第一次启动 PS 本来就慢，请等 PS 界面完全出来（能看到工具栏）后再点一次「生成录用」。"
            )
        else:
            head = f"连不上已经在运行的 Photoshop（已等 {budget} 秒）。"
        return (
            f"{head}\n"
            "还不行就按顺序检查：\n"
            "1. 手动打开 Photoshop，如有配置错误（如错误 16），请先联系主管修复，暂勿重复生成\n"
            "2. 设置里的 Photoshop 路径指向 Photoshop.exe（不是快捷方式）\n"
            "3. 请在同一 Windows 桌面、同一用户和相同权限下启动客户端与 Photoshop\n"
            "4. 重装/修复安装 Photoshop（COM 组件可能未注册）"
        )

    @staticmethod
    def _hide_window_win32(app) -> bool:
        """Win32 兜底：部分精简版 PS 的 COM/JSX visible 都是空实现，
        窗口照常显示。直接 ShowWindow(SW_HIDE) 主窗口——任务栏图标
        随窗口一起消失，也就没有闪烁。只在 Windows 且前两级失败时用。
        """
        if sys.platform != "win32":
            return False
        try:
            import ctypes

            hwnd = int(app.WindowHandle)
        except Exception:  # noqa: BLE001 - 拿不到句柄就找主窗口
            hwnd = 0
        user32 = ctypes.windll.user32
        if not hwnd or not user32.IsWindow(hwnd):
            hwnd = user32.FindWindowW("Photoshop", None)
        if not hwnd:
            return False
        return bool(user32.ShowWindow(hwnd, 0)) or not user32.IsWindowVisible(hwnd)

    @staticmethod
    def _hide_window(app) -> None:
        """让员工出图时看不到 PS 窗口，也不出现任务栏闪烁。

        部分 PS 构建（真机 2024 实测）COM 的 Visible 属性读写都报
        「内部错误」；还有构建的 JSX app.visible 是空实现（赋值返回
        false 但窗口不隐藏）。三级兜底：COM → JSX → Win32 ShowWindow。
        全部失败也不阻断连接：窗口可见只是体验问题，不该让员工生不出图。
        """
        com_ok = False
        try:
            app.Visible = False
            com_ok = True
        except (AttributeError,) + COM_ERRORS:
            pass
        if not com_ok:
            try:
                app.DoJavaScript("app.visible = false;")
            except Exception:  # noqa: BLE001 - 隐藏失败不影响生成
                logger.debug("隐藏 Photoshop 窗口失败（不影响生成）", exc_info=True)
        if sys.platform == "win32":
            try:
                if not PSConnector._window_visible(app):
                    return
                PSConnector._hide_window_win32(app)
            except Exception:  # noqa: BLE001
                logger.debug("Win32 隐藏 Photoshop 窗口失败（不影响生成）", exc_info=True)

    @staticmethod
    def _window_visible(app) -> bool:
        """主窗口现在还看得见吗（COM/JSX 可能是空实现，必须实证）。"""
        import ctypes

        user32 = ctypes.windll.user32
        try:
            hwnd = int(app.WindowHandle)
        except Exception:  # noqa: BLE001
            hwnd = user32.FindWindowW("Photoshop", None)
        if not hwnd or not user32.IsWindow(hwnd):
            return False
        return bool(user32.IsWindowVisible(hwnd))

    def connect(self, photoshop_exe: str = "", progid: str = "") -> None:
        """连接 Photoshop；PS 没开就先把它拉起来，再等 COM 就绪。

        重试预算按"PS 在不在跑"分档（冷启 60s / 已运行 10s），原因见 ps_retry
        文件头：旧实现只有约 6 秒，而冷启动要 15~40 秒——员工装好软件后第一次
        点生成必然失败，还会入库一条 failed 并触发失败告警。

        Parameters
        ----------
        photoshop_exe:
            配置里的 Photoshop 路径。以前赋值后从未使用，现在用来提前拉起进程。
        progid:
            版本专属 COM ProgID（如 Photoshop.Application.180）。多版本共存机器上
            版本无关 ProgID 的注册可能指向另一版（CurVer 说 2024、CLSID 指向 CS6），
            员工在设置里钉住版本后必须用它连接，且失败时**不静默回落**到版本无关
            ProgID——连到另一版比连不上更糟（字体/渲染不同，成品和预览对不上）。
        """
        ensure_com_available()

        # 在未初始化 COM 的线程（如 sidecar/服务线程）中必须先 CoInitialize，
        # 否则 Dispatch 抛 "尚未调用 CoInitialize" (-2147221008)。
        # 已初始化的线程重复调用是幂等的（嵌套计数），无副作用。
        try:
            if not self._com_initialized:
                pythoncom.CoInitialize()
                self._com_initialized = True
        except Exception:  # noqa: BLE001
            pass

        cold_start = not ps_retry.is_photoshop_running(win32com)
        if cold_start:
            ps_retry.prelaunch(photoshop_exe)

        deadline = time.monotonic() + ps_retry.budget_for(cold_start)
        attempt = 0
        last_exception: Exception | None = None
        target_progid = (progid or "").strip() or "Photoshop.Application"

        while attempt < ps_retry.MAX_ATTEMPTS:
            try:
                self.app = win32com.client.Dispatch(target_progid)
                self._hide_window(self.app)
                if attempt:
                    logger.info("Photoshop 已就绪（等了 %d 轮）", attempt)
                return
            except Exception as exc:
                kind = ps_retry.classify(exc)
                if kind == ps_retry.FATAL:
                    # 没装/没注册/已崩溃：再等也没用，别让员工对着转圈等 60 秒
                    message = ps_retry.fatal_message(exc)
                    if progid and ps_retry.error_code(exc) == 0x80040154:
                        message = (
                            f"设置里选定的 Photoshop 版本（{progid}）没有 COM 注册。\n"
                            "请到 设置 → 高级 重新选择版本或改回「自动」，"
                            "并确认该版本没有被卸载。"
                        )
                    raise RuntimeError(message) from exc
                if kind != ps_retry.RETRY:
                    raise
                last_exception = exc
                attempt += 1
                if attempt >= ps_retry.MAX_ATTEMPTS or time.monotonic() >= deadline:
                    break
                delay = ps_retry.retry_delay(attempt - 1)
                logger.info("Photoshop 启动中，%.1f 秒后重试（第 %d 次）", delay, attempt)
                time.sleep(delay)

        message = self._connect_failed_message(cold_start)
        if progid:
            message += f"\n当前钉住的版本：{progid}（设置 → 高级 可改回自动）"
        raise RuntimeError(message) from last_exception

    def set_display_dialogs(self, mode: int = 3) -> None:
        """
        Set Photoshop display dialogs mode.
        1: psDisplayAllDialogs
        2: psDisplayErrorDialogs
        3: psDisplayNoDialogs
        """
        if self.app:
            if self._original_dialogs is None:
                with contextlib.suppress((AttributeError,) + COM_ERRORS):
                    self._original_dialogs = self.app.DisplayDialogs
            with contextlib.suppress((AttributeError,) + COM_ERRORS):
                self.app.DisplayDialogs = mode

    def open_document(self, psd_path: Path):
        """
        Open a PSD document in Photoshop.
        """
        if self.app is None:
            raise RuntimeError("Photoshop COM 未连接")
        try:
            # Ensure absolute path to avoid ambiguity
            return self.app.Open(str(psd_path.resolve()))
        except Exception as exc:
            # Check for common "User Cancelled" error (happens if PS dialogs
            # are blocking or user hits cancel on font missing)
            # Or file corrupt.
            # We can't fix corrupt files, but we can give better error message.
            raise RuntimeError(
                f"PSD 文件无法打开: {psd_path}\n"
                f"原因: {exc}\n"
                "请检查文件是否损坏，或 Photoshop 是否有未处理的弹窗。"
            ) from exc

    def _match_text(self, source: str, pattern: str, regex: bool, match_mode: str) -> bool:
        """Check whether text matches pattern.（实现收拢到 ps_text，方法保留供调用方使用）"""
        return _match_text_impl(source, pattern, regex, match_mode)

    def _replace_text(
        self, source: str, pattern: str, replacement: str, regex: bool, match_mode: str
    ) -> str:
        """Replace text according to configuration.（实现收拢到 ps_text，方法保留供调用方使用）"""
        return _replace_text_impl(source, pattern, replacement, regex, match_mode)

    def get_all_text_layers(self, document) -> List[str]:
        """
        Scan document and return list of all text layer contents.
        """
        texts = []

        def process_layers(layers_obj):
            """
            递归遍历图层组，查找所有文本图层的内容。

            Args:
                layers_obj: Photoshop 图层集合对象
            """
            for layer in layers_obj:
                # 检查是否为 LayerSet (Group)
                if getattr(layer, "TypeName", "") == "LayerSet":
                    process_layers(layer.Layers)
                    continue

                # 检查是否为文本图层
                if getattr(layer, "Kind", None) == 2:
                    try:
                        text_item = layer.TextItem
                        content = text_item.Contents
                        if content:
                            texts.append(content)
                    except (AttributeError,) + COM_ERRORS:
                        pass

        if document:
            process_layers(document.Layers)

        return texts

    def close_document(self, document) -> None:
        """
        Close Photoshop document without saving.
        """
        document.Close(2)

    def disconnect(self) -> None:
        """
        断开与 Photoshop COM 的连接并释放资源。
        应在不再需要使用 Photoshop 时调用此方法。
        """
        if self.app is not None:
            if self._original_dialogs is not None:
                try:
                    self.app.DisplayDialogs = self._original_dialogs
                except Exception as exc:
                    logger.warning("恢复 Photoshop 对话框设置失败: %s", exc)
                finally:
                    self._original_dialogs = None
            try:
                # 释放 COM 对象引用
                self.app = None
            except Exception:
                pass
        # 强制垃圾回收以释放 COM 资源
        import gc

        gc.collect()
        # 与 connect 里的 CoInitialize 配对：不配对会随每次连接累积 COM 引用
        if self._com_initialized and pythoncom is not None:
            try:
                pythoncom.CoUninitialize()
            except Exception:  # noqa: BLE001
                pass
            finally:
                self._com_initialized = False
