"""生成任务路由（拆自 server.py）：/export 启动、/export/status 轮询、/export/cancel 取消。

COM 跑在 worker 子进程（executor），这里只编排：校验参数 → 起任务 →
终态交给 settler 结算（记录上报 / 离线入队 / 缓存），本文件不再碰数据库和网络。
_client 由 create_sidecar 晚绑定传入，测试 monkeypatch 必须在请求时生效。
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

from flask import Flask, jsonify, request

from core.runner import DEFAULT_FILENAME_RULE, FILENAME_RULES  # noqa: E402

from . import environment, queue, settler, task_paths
from .api_client import ServerError
from .config import app_data_dir, load_config
from .executor import HEARTBEAT_STALE_S, BusyError
from .file_ops import _ensure_output_dir, _ensure_template, check_writable_dir
from .ps_info import _resolve_ps
from .timeout import HARD_TIMEOUT_S
from .worker import read_json

logger = logging.getLogger(__name__)

# 另一个线程正在结算时，最多等它这么久再回「还在处理」
SETTLE_WAIT_S = 5.0


def _wait_settled(task_id: str, timeout_s: float = SETTLE_WAIT_S) -> dict | None:
    """等另一个线程把 result.json 写出来（很短，正常几十毫秒）"""
    task_dir = task_paths.task_dir(app_data_dir(), task_id)
    if task_dir is None:
        return None
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        cached = settler.read_result(task_dir)
        if cached is not None:
            return cached
        time.sleep(0.05)
    return None


def _recover_status(folder: Path | None, params: dict | None, task_id: str) -> dict:
    if folder and params:
        cached = settler.read_result(folder)
        if cached is not None:
            return cached
        try:
            now = time.time()
            age = now - (folder / "heartbeat").stat().st_mtime
            elapsed = now - (folder / "params.json").stat().st_mtime
            if abs(age) <= HEARTBEAT_STALE_S and abs(elapsed) < HARD_TIMEOUT_S:
                return dict(ok=True, state="running", finished=False, elapsed_s=max(0, elapsed), heartbeat_stale=False)
        except OSError:
            pass
    return dict(ok=False, state="uncertain", uncertain=True, finished=True, task_id=task_id,
                error="上次任务没有可确认的结果，请先核对成品保存目录，再决定是否重新生成")


def register_export_routes(app: Flask, executor, _client) -> None:
    @app.post("/export/image")
    def use_image():
        """只操作本次任务生成的本机成品，重复记录不从服务器取旧图。"""
        body = request.get_json(silent=True) or {}
        folder = task_paths.task_dir(app_data_dir(), body.get("task_id"))
        result = (settler.read_result(folder) if folder else None) or {}
        params = (read_json(folder / "params.json") if folder else None) or {}
        cfg = load_config()
        if not result.get("ok") or not queue.belongs(params, cfg) or not cfg.output_dir:
            return jsonify(ok=False, error="未找到当前员工的成品，请打开成品文件夹核对")
        try:
            image = Path(result.get("image_path") or "").resolve(strict=True)
            if image.suffix.lower() != ".jpg" or image.parent != Path(cfg.output_dir).resolve() or not image.is_file():
                return jsonify(ok=False, error="成品不在当前成品保存目录中")
            if body.get("action") == "open":
                os.startfile(image)
            elif body.get("action") == "copy":
                import win32clipboard
                from PIL import Image

                with Image.open(image) as src, BytesIO() as stream:
                    src.convert("RGB").save(stream, "BMP")
                    dib = stream.getvalue()[14:]  # CF_DIB 不含 BMP 文件头
                win32clipboard.OpenClipboard()
                try:
                    win32clipboard.EmptyClipboard()
                    win32clipboard.SetClipboardData(win32clipboard.CF_DIB, dib)
                finally:
                    win32clipboard.CloseClipboard()
            else:
                return jsonify(ok=False, error="不支持的成品操作"), 400
            return jsonify(ok=True)
        except FileNotFoundError:
            return jsonify(ok=False, error="本机成品已移动或删除，请打开成品文件夹核对")
        except Exception:
            logger.exception("操作成品失败")
            return jsonify(ok=False, error="无法打开或复制成品，请检查文件和剪贴板后重试")

    # ========== 生成（启动 + 轮询，COM 在 worker 子进程里）==========
    @app.post("/export")
    def export():
        payload = request.get_json(silent=True) or {}
        template_id = str(payload.get("template_id") or "").strip()
        author = str(payload.get("author") or "").strip()
        title = str(payload.get("title") or "").strip()
        partner_name = str(payload.get("partner_name") or "").strip()

        if not template_id:
            return jsonify({"ok": False, "error": "请先选择期刊"}), 400
        if len(partner_name) > 100:
            return jsonify({"ok": False, "error": "合作代理名称不能超过 100 字"}), 400
        if not author or not title:
            return jsonify({"ok": False, "error": "作者和标题都必须填写"}), 400
        if len(author) > 50 or len(title) > 100:
            return jsonify({"ok": False, "error": "作者最多 50 字，标题最多 100 字"}), 400

        cfg = load_config()
        if any(k in payload and payload[k] != getattr(cfg, k) for k in ("employee_name", "server_url", "output_dir")):
            return jsonify(ok=False, error="员工信息、连接或成品保存目录已变更，请刷新后核对再生成"), 409
        if not cfg.employee_name:
            return jsonify({"ok": False, "error": "请先在设置里填写你的姓名"}), 400
        problem = environment.placeholder_error(cfg.author_placeholder, cfg.title_placeholder)
        if problem or cfg.title_placeholder in author:
            return jsonify(ok=False, error=problem or "作者中含有标题占位文字，请先修改"), 400

        # 1) 解析本机模板路径（模板归员工本机管，不再从服务器下载）
        try:
            template_file, template = _ensure_template(cfg, template_id)
            _ensure_output_dir(cfg)
            check_writable_dir(app_data_dir() / "executions", "任务目录")
        except ServerError as e:
            return jsonify({"ok": False, "error": e.message}), 200
        journal_name = str(payload.get("journal_name") or template.get("journal") or "").strip()
        if not journal_name:
            return jsonify({"ok": False, "error": "请先在模板设置中选择所属期刊"}), 400

        # 2) 启动 worker 子进程。忙时立刻拒绝——员工连点第二下必须得到明确反馈
        work_date = _client(cfg).business_today(timeout=0.5).isoformat()
        params = {
            "template_path": str(template_file),
            "attempt_key": uuid.uuid4().hex,
            "attempt_at": datetime.now(timezone.utc).isoformat(),
            # 同一作品重试共享 job_key；单次执行仍有独立 attempt_key。
            # 服务端要求 64 位十六进制（sha256）；uuid5().hex 只有 32 位，
            # 会让每一条成功上报都被 400「作品标识无效」拒绝。
            "job_key": hashlib.sha256("\n".join([
                work_date,
                cfg.employee_name, cfg.server_url.rstrip("/"), template["id"],
                journal_name, partner_name,
                author, title, cfg.output_dir,
            ]).encode("utf-8")).hexdigest(),
            "author": author,
            "title": title,
            "output_dir": cfg.output_dir,
            "backup_enabled": cfg.backup_enabled,
            "backup_dir": cfg.backup_dir,
            "output_format": "JPG",
            "jpg_quality": cfg.jpg_quality,
            "author_placeholder": cfg.author_placeholder or "{{作者}}",
            "title_placeholder": cfg.title_placeholder or "{{标题}}",
            # 命名规则在这里收口：非法值一律回落到默认，别把脏配置传进 worker
            "filename_rule": cfg.filename_rule
            if cfg.filename_rule in FILENAME_RULES
            else DEFAULT_FILENAME_RULE,
            # 识别出的真实路径：worker 拿它连接/记日志，员工手填为空时
            # 以前这里传的是空串，日志里看不出到底连的是哪个 PS
            "ps_path": _resolve_ps(cfg).path,
            # 员工钉住的版本（空 = 自动）。多版本共存时 COM 必须用版本专属
            # ProgID，否则版本无关注册可能连到另一版
            "ps_progid": cfg.ps_progid,
            # 生成当天的日期：离线记录可能隔天才补传，服务端不给就用补传当天，
            # 日报/统计会把它算到错误的一天。日期以服务端业务日期为准，
            # 不认员工机时钟（时区/手工改时间都会让"今天"错一天）。
            "work_date": work_date,
            # 以下仅用于任务完成后上报，worker 不读
            "template_id": template["id"],
            "template_name": template["name"],
            "journal_name": str(template.get("journal") or journal_name),
            "partner_name": partner_name,
            "employee_name": cfg.employee_name,
            "server_url": cfg.server_url.rstrip("/"),
        }
        if not environment.probe_lock.acquire(blocking=False):
            return jsonify(ok=False, error="正在检测环境，请稍后生成"), 409
        try:
            task_id = executor.start(params)
        except BusyError as e:
            return jsonify({"ok": False, "error": str(e), "busy": True}), 409
        finally:
            environment.probe_lock.release()
        return jsonify({"ok": True, "task_id": task_id, "state": "started"})

    @app.get("/export/status")
    def export_status():
        task_id = str(request.args.get("task_id") or "").strip()
        if not task_id:
            return jsonify({"ok": False, "error": "缺少 task_id"}), 400
        if not task_paths.is_valid(task_id):
            # 400 而不是 404：这个 id 永远不可能是我们发的，说清是参数问题
            logger.warning("拒绝非法的 task_id（轮询）: %r", task_id)
            return jsonify({"ok": False, "error": task_paths.reject_message()}), 400

        cfg = load_config()
        folder = task_paths.task_dir(app_data_dir(), task_id)
        params = read_json(folder / "params.json") if folder else None
        if params and not queue.belongs(params, cfg):
            return jsonify(ok=False, finished=True, error="请切回原服务器和员工查看任务"), 403
        status = executor.status(task_id)
        snapshot = {k: (params or {}).get(k, "") for k in ("author", "title", "template_id", "partner_name")}
        if status.get("state") == "unknown" or (status.get("finished") and not params):
            recovered = _recover_status(folder, params, task_id)
            if params and recovered["finished"]:
                recovered["snapshot"] = snapshot
            return jsonify(recovered)
        if not status.get("finished"):
            return jsonify({"ok": True, "state": status.get("state"), "finished": False, **status})

        # 结算线程可能已经在后台完成。先读缓存，避免 local=1 每次轮询都把
        # 已结算任务伪装成“同步中”，也避免重复启动后台结算线程。
        cached = settler.read_result(folder) if folder else None
        if cached is not None:
            return jsonify({**cached, "snapshot": snapshot})

        # 本机出图和服务器结算分开。图片落盘后立即释放前端，结算继续由后台线程完成。
        if request.args.get("local") == "1" and status.get("success") and status.get("image_path"):
            image = Path(status["image_path"])
            threading.Thread(
                target=settler.settle_task,
                args=(task_id, _client),
                kwargs={"status": status, "cfg": cfg},
                name=f"settle-{task_id}", daemon=True,
            ).start()
            return jsonify({
                "ok": True, "finished": True, "local_complete": True, "syncing": True,
                "task_id": task_id, "image_path": str(image), "image_name": image.name,
                "uploaded": False, "queued": False, "dead_lettered": False, "duplicate": False,
                "upload_message": "图片已保存，服务器同步在后台进行", "record_id": None,
                "warnings": status.get("warnings", []), "duration_ms": status.get("duration_ms", 0),
                "snapshot": snapshot,
            })

        # 终态只结算一次（结果写 result.json，之后每次轮询返回同一份）。
        # 上报本身不归这个接口：员工关窗/断线时没人轮询，记录会永久丢失，
        # 所以结算逻辑在 settler 里，后台线程和启动对账走的是同一个幂等函数。
        payload = settler.settle_task(task_id, _client, status=status, cfg=cfg)
        if payload is None:
            # 后台线程正在结算同一个任务：等它一会儿，别让员工多等一个轮询周期
            payload = _wait_settled(task_id)
        if payload is None:
            return jsonify({"ok": True, "state": status.get("state"), "finished": False, "settling": True})
        return jsonify({**payload, "snapshot": snapshot})

    @app.post("/export/cancel")
    def export_cancel():
        """取消当前生成。

        之前没有这个入口：PS 卡在对话框或大模板上挂住时，前端永远停在
        "正在导出图片… Ns"，按钮一直禁用，员工唯一出路是关掉整个软件。
        现在前端等久了就把主按钮变成「取消生成」。
        """
        payload = request.get_json(silent=True) or {}
        task_id = str(payload.get("task_id") or "").strip()
        if not task_id:
            # 没带 task_id 就取消当前唯一在跑的任务：客户端是单任务模型，
            # 前端也不必自己记 id 才能自保
            task_id = executor.running_task() or ""
        if not task_id:
            return jsonify({"ok": False, "error": "当前没有正在生成的任务"}), 200
        if not task_paths.is_valid(task_id):
            # 不带 task_id 时取的是 executor 自己记的 id（必然合法），
            # 能走到这里的只有前端传上来的串
            logger.warning("拒绝非法的 task_id（取消）: %r", task_id)
            return jsonify({"ok": False, "error": task_paths.reject_message()}), 400

        ok, message = executor.cancel(task_id)
        return jsonify({"ok": ok, "task_id": task_id, "error": None if ok else message, "message": message}), 200
