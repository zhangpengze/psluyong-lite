"""按需检查生成环境，不创建正式任务。"""

import contextlib
import subprocess
import sys
import threading
from pathlib import Path

from . import conn_test
from .api_client import ServerError
from .config import app_data_dir, template_dir_of
from .file_ops import _ensure_output_dir, check_writable_dir, list_local_templates, validate_psd
from .ps_info import _resolve_ps

probe_lock = threading.Lock()


def placeholder_error(author: str, title: str) -> str:
    a, t = author.strip(), title.strip()
    if not a or not t:
        return "请填写作者和标题占位文字"
    if a in t or t in a:
        return "作者和标题占位文字不能相同或互相包含"
    return ""


def probe_com(progid: str = ""):
    from core.ps_connector import PSConnector

    ps = PSConnector()
    try:
        ps.connect(progid=progid)
        return 0 if ps.app.Version else 1
    except Exception as exc:
        # 错误码要带回去：同样是"连不上"，拒绝访问(0x80070005)、组件未注册、
        # 配置错误的处置完全不同，吞掉异常只留 returncode 会让界面永远猜。
        from core.ps_com_errors import format_com_error

        # 子进程 stderr 默认走控制台代码页（中文系统是 GBK），父进程按 UTF-8 读。
        with contextlib.suppress(Exception):
            sys.stderr.reconfigure(encoding="utf-8", errors="replace")
        try:
            hresult = int(getattr(exc, "hresult", 0) or 0)
        except (TypeError, ValueError):
            hresult = 0
        print(format_com_error(exc) if hresult else str(exc), file=sys.stderr, flush=True)
        # HRESULT 低 16 位塞进退出码（0x0005=拒绝访问）；无 HRESULT 用 1。
        # 只取低 16 位是因为 Windows 退出码是 32 位无符号，负数会被绕回。
        return (hresult & 0xFFFF) or 1
    finally:
        ps.disconnect()


def check_ps(cfg):
    install = _resolve_ps(cfg)
    if install.override_missing:
        raise ServerError("指定路径不存在，请重新选择 Photoshop")
    # COM 调用本身也可能挂起，超时只停止检测进程，不结束员工的 Photoshop。
    cmd = [sys.executable]
    if not getattr(sys, "frozen", False):
        cmd.extend(["-m", "client.sidecar.server"])
    probe_args = ["--probe-ps"]
    if getattr(cfg, "ps_progid", ""):
        probe_args.append(cfg.ps_progid)
    try:
        result = subprocess.run(
            [*cmd, *probe_args], cwd=Path(__file__).resolve().parents[2],
            timeout=75, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", errors="replace",
        )
    except subprocess.TimeoutExpired:
        raise ServerError("自动化检测超时，请检查 Photoshop 是否有弹窗") from None
    if result.returncode:
        detail = (result.stderr or "").strip().splitlines()
        reason = detail[-1].strip() if detail else ""
        if result.returncode == 0x0005:  # E_ACCESSDENIED：安全软件/权限拦截的典型码
            raise ServerError(
                "Windows 拒绝访问 Photoshop 自动化组件（错误码 5）。"
                "若目录检测同时报错，多半是安全软件在拦截客户端："
                "请把客户端与 Python 加入安全软件信任区，并确认 Photoshop 与客户端"
                "在同一用户、相同权限下运行"
            ) from None
        raise ServerError(
            f"自动化连接失败：{reason}" if reason
            else "自动化连接失败，请先手动打开 Photoshop 检查安装和授权"
        ) from None
    version = f" {install.version}" if install.version else ""
    return f"自动化连接已验证{version}"


def check_environment(cfg, *, scope="full"):
    checks = []

    def add(name, ok, message):
        checks.append({"name": name, "ok": ok, "message": message})

    def run(name, check):
        try:
            add(name, True, check())
        except (ServerError, OSError) as exc:
            add(name, False, str(exc))

    def templates():
        items = list_local_templates(cfg)
        if not items:
            raise ServerError("未找到 PSD，请检查模板目录")
        for item in items:
            try:
                with (template_dir_of(cfg) / item["filename"]).open("rb") as stream:
                    validate_psd(stream)
            except (ServerError, OSError) as exc:
                raise ServerError(f"{item['filename']}：{exc}") from None
        return f"{len(items)} 个 PSD 结构可读"

    def output():
        _ensure_output_dir(cfg)
        check_writable_dir(app_data_dir() / "executions", "任务目录")
        return "输出和任务目录可写"

    def backup():
        target = Path(cfg.backup_dir)
        if not target.is_absolute() or target.resolve() == Path(cfg.output_dir).resolve():
            raise ServerError("请选择与成品目录不同的完整备份路径")
        check_writable_dir(target, "备份目录")
        return "备份目录可写"

    if scope == "full":
        verdict = conn_test.probe(cfg.server_url, cfg.api_key)
        reachable = verdict["server_reachable"]
        add("服务器", reachable, "可连接" if reachable else verdict["message"])
        add("身份验证", verdict["key_ok"], ("通过" if verdict["key_ok"] else verdict["message"]) if reachable else "未验证")
    run("目录", output)
    if cfg.backup_enabled:
        run("备份目录", backup)
    if scope == "directories":
        return checks
    if scope == "local":
        run("Photoshop", lambda: check_ps(cfg))
        return checks
    run("模板", templates)
    error = placeholder_error(cfg.author_placeholder, cfg.title_placeholder)
    add("占位文字", not error, error or "配置无冲突")
    run("Photoshop", lambda: check_ps(cfg))
    return checks
