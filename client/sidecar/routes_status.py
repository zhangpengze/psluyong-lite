"""状态与配置路由（拆自 server.py）：/health /status /ps /ps/detect /config。

client_of 是 create_sidecar 传入的晚绑定 client 工厂——测试
monkeypatch.setattr(server, "_client", ...) 必须在请求时生效，
所以这里只通过参数拿到它，不在模块级 import 具体实现。
"""

from __future__ import annotations

import logging
import platform
import sys
from dataclasses import replace

from flask import Flask, jsonify, request

from core.ps_connector import COM_AVAILABLE, COM_ERROR_MESSAGE  # noqa: E402

from . import __version__, conn_test, environment, queue, queue_origins, settler
from .config import (
    ConfigBusyError,
    add_partner,
    last_recovery,
    load_config,
    sanitize_config_patch,
    update_config,
)
from .ps_info import _resolve_ps

logger = logging.getLogger(__name__)

# 服务端可达性探测缓存：/status 被三个窗口每 60 秒轮询，而服务端不可达时
# 一次 health() 要等 3 秒超时——直接放在请求路径上会让首屏和每次轮询都卡住。
# 按服务器地址分别缓存，改地址后立刻重新探测（不会拿旧地址的结果冒充）。
_REACH: dict[str, tuple[float, bool]] = {}
_REACH_TTL_S = 10.0


def _server_reachable(client, base: str) -> bool:
    import time

    now = time.monotonic()
    hit = _REACH.get(base)
    if hit and now - hit[0] < _REACH_TTL_S:
        return hit[1]
    ok = client.health()
    _REACH[base] = (now, ok)
    return ok


def register_status_routes(app: Flask, executor, _client) -> None:
    # ========== 状态 ==========
    @app.get("/health")
    def health():
        return jsonify({"ok": True, "com_available": COM_AVAILABLE, "platform": sys.platform})

    @app.get("/status")
    def status():
        cfg = load_config()
        client = _client(cfg)
        from .config import app_data_dir
        from . import server_config

        blocked = queue.blocked_items(cfg)
        configured = server_config.configured(cfg)

        return jsonify(
            {
                "ok": True,
                "server_configured": configured,
                "server_reachable": configured and _server_reachable(
                    client, getattr(cfg, "server_url", "")
                ),
                "com_available": COM_AVAILABLE,
                "com_error": COM_ERROR_MESSAGE,
                "platform": platform.platform(),
                # 本机 Photoshop 的自动识别结果：路径/版本/怎么找到的。
                # 员工不必再手填路径——装哪版、装在哪个盘都能认出来
                "ps": _resolve_ps(cfg).to_dict(),
                "config": cfg.to_dict(),
                "origins": queue_origins.origins(cfg),
                "pending": len(queue.scoped(queue.pending(), cfg)),
                "dead": len(queue.scoped(queue.dead_letters(), cfg)),
                # 跑完了但还没结算（既没进服务器也没进队列）的次数。
                # 正常情况恒为 0；非 0 说明结算一直失败（磁盘满/本地服务异常），
                # 界面要让员工知道"有几次生成还没报上去"，而不是等月底对账才发现
                "unsynced": len(settler.unsettled_task_ids(min_age_s=settler.UNSYNCED_MIN_AGE_S, cfg=cfg)),
                # 被环境/配置拦住的积压（401/403/404）：必须让员工看见原因，
                # 否则"待补传 N 条"永远不减少，而根因在设置里的 API Key 或服务器地址
                "pending_blocked": len(blocked),
                "blocked_reason": blocked[0]["reason"] if blocked else "",
                "machine": platform.node(),
                "busy": executor.running_task() is not None,
                # 版本与日志路径：员工报障时直接复制走，不用再问"你装的哪版"
                "version": __version__,
                "log_dir": str(app_data_dir() / "logs"),
                # 配置被自愈过（损坏→从备份恢复 / 重置为默认值）：
                # 空字符串表示没事。界面只在非空时提示一次，免得员工
                # 对着"服务器离线"瞎猜
                "config_recovered": last_recovery(),
            }
        )

    # ========== Photoshop 自动识别 ==========
    @app.get("/ps")
    def get_ps():
        """当前机器上的 Photoshop（手填优先，否则自动识别）。"""
        return jsonify({"ok": True, "ps": _resolve_ps(load_config()).to_dict()})

    @app.post("/ps/detect")
    def detect_ps():
        """重新识别：装完 PS / 换版本后点一下"重新识别"就走这里。

        故意不做成写配置：识别是运行时的事，把结果落到 ps_path 会让
        "自动识别"悄悄变成"写死路径"，员工下次换版本反而对不上。
        """
        return jsonify({"ok": True, "ps": _resolve_ps(load_config()).to_dict()})

    @app.post("/environment")
    def environment_check():
        if executor.running_task() or not environment.probe_lock.acquire(blocking=False):
            return jsonify(ok=False, error="正在生成或检测，请稍后再试"), 409
        try:
            # 引导仅检查当前表单中的本机路径，不保存配置，也不重复请求服务器。
            data = request.get_json(silent=True)
            cfg = load_config()
            if data is None:
                return jsonify(ok=True, checks=environment.check_environment(cfg))
            if not isinstance(data, dict) or data.get("scope") not in ("local", "directories"):
                return jsonify(ok=False, error="无效的环境检查范围"), 400
            clean, errors = sanitize_config_patch(data.get("paths"))
            if errors or clean.keys() - {"ps_path", "output_dir", "backup_dir", "backup_enabled"}:
                return jsonify(ok=False, error="请检查路径设置"), 400
            checks = environment.check_environment(replace(cfg, **clean), scope=data["scope"])
            return jsonify(ok=True, checks=checks)
        finally:
            environment.probe_lock.release()

    # ========== 配置 ==========
    @app.post("/config/partners")
    def append_partner():
        data = request.get_json(silent=True)
        name = data.get("name") if isinstance(data, dict) else None
        if not isinstance(name, str):
            return jsonify(ok=False, error="请填写合作代理名称"), 400
        try:
            return jsonify(ok=True, partners=add_partner(name))
        except ValueError as exc:
            return jsonify(ok=False, error=str(exc)), 400
        except (ConfigBusyError, OSError):
            return jsonify(ok=False, error="本机设置暂时无法写入，请稍后重试"), 503

    @app.get("/config")
    def get_config():
        return jsonify({"ok": True, "config": load_config().to_dict()})

    @app.post("/config")
    def set_config():
        payload = request.get_json(silent=True) or {}
        clean, errors = sanitize_config_patch(payload)
        cfg = load_config()
        if {"backup_enabled", "backup_dir", "output_dir"} & clean.keys() and clean.get("backup_enabled", cfg.backup_enabled):
            from pathlib import Path

            backup = Path(clean.get("backup_dir", cfg.backup_dir))
            output = Path(clean.get("output_dir", cfg.output_dir))
            if not backup.is_absolute() or backup == output:
                errors.append("备份目录必须是完整路径，且不能与成品保存目录相同")
        if {"author_placeholder", "title_placeholder"} & clean.keys():
            problem = environment.placeholder_error(clean.get("author_placeholder", cfg.author_placeholder),
                                                    clean.get("title_placeholder", cfg.title_placeholder))
            if problem:
                errors.append(problem)
        if executor.running_task() and any(
            k in clean and clean[k] != getattr(cfg, k)
            for k in ("server_url", "api_key", "employee_name", "template_dir", "output_dir", "ps_path", "ps_progid")
        ):
            return jsonify(ok=False, error="正在生成，请等任务完成后再修改员工姓名、连接或目录"), 409
        if errors:
            # 整包拒绝：只写一半会让配置文件处在"部分生效"的状态，
            # 员工看到的界面和实际行为对不上，比直接报错难查得多
            logger.warning("配置保存被拒绝: %s", "；".join(errors))
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": "；".join(errors),
                        "config": load_config().to_dict(),
                    }
                ),
                400,
            )
        # 读-改-写在同一把锁里：窗口位置记忆、主题切换、别的窗口保存
        # 可能正同时进来，分成 load/save 两步会互相覆盖
        try:
            cfg = update_config(clean)
        except ConfigBusyError as e:
            # 配置文件正被别的程序占着：宁可报"稍后重试"，也不能拿默认值
            # 回写把员工的服务器地址和 Key 冲掉
            logger.warning("配置保存失败：%s", e)
            return jsonify({"ok": False, "error": str(e)}), 503
        logger.info("配置已保存 employee=%s server=%s", cfg.employee_name, cfg.server_url)
        return jsonify({"ok": True, "config": cfg.to_dict()})

    @app.post("/config/test")
    def test_config():
        """测**表单里此刻填的**地址和 Key，不读磁盘、不落盘。

        以前这个按钮打的是 /status（读磁盘旧配置），toast 却打印表单里的新地址：
        改了地址提示"连接成功"，保存后连不上。测的是哪一份配置，必须就是
        员工眼前这一份。
        """
        payload = request.get_json(silent=True) or {}
        result = conn_test.probe(
            str(payload.get("server_url") or ""), str(payload.get("api_key") or "")
        )
        logger.info("测试连接：%s（%s）", result["level"], result["message"])
        return jsonify({"ok": True, "result": result})
