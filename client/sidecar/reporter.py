"""记录字段组装与上报（从 routes_export 抽出来的副作用）

单独一个文件的原因：这段代码要发网络请求、要把失败记录塞进离线队列，
和"什么时候结算、结算几次"（settler.py）是两件事。混在一起时改上报口径
（比如 401 该不该删记录）容易碰到幂等判定，反过来也一样。
"""

from __future__ import annotations

import json
import logging
import os
import platform
from pathlib import Path

from . import queue
from .api_client import ServerError
from .config import ClientConfig, app_data_dir
from .worker import read_json

logger = logging.getLogger(__name__)

LOG_TAIL_LINES = 3
LOG_TAIL_CHARS = 300


def log_tail(lines: int = LOG_TAIL_LINES, max_chars: int = LOG_TAIL_CHARS) -> str:
    """取 worker 日志尾部，给失败记录当"现场"。

    员工只会说"生不出来"，而 PS 的真实报错在 worker.log 里。把最后几行带上，
    后台详情页就能直接看到原因，不用再让对方去找 %APPDATA% 下的日志文件。
    """
    path = app_data_dir() / "logs" / "worker.log"
    try:
        # 日志按 2MB 轮转，直接读尾部的 8KB 足够覆盖最后几行
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 8192))
            raw = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    picked = [line.strip() for line in raw.splitlines() if line.strip()][-lines:]
    return " / ".join(picked)[-max_chars:]


def record_fields(cfg: ClientConfig, task_dir: Path, status: dict, error_message: str) -> dict:
    params = read_json(task_dir / "params.json") or {}
    warnings = list(status.get("warnings") or [])
    if not status.get("success"):
        tail = log_tail()
        if tail:
            warnings.append(f"客户端日志：{tail}")
    return {
        "work_date": params.get("work_date", ""),
        "generated_at": status.get("generated_at", ""),
        "attempt_key": params.get("attempt_key", ""),
        "attempt_at": params.get("attempt_at", ""),
        "job_key": params.get("job_key", ""),
        "template_version": status.get("template_version", ""),
        "employee_name": params.get("employee_name") or cfg.employee_name,
        "template_id": params.get("template_id", ""),
        "template_name": params.get("template_name", ""),
        "journal_name": params.get("journal_name", ""),
        "partner_name": params.get("partner_name", ""),
        "author": params.get("author", ""),
        "title": params.get("title", ""),
        "client_machine": platform.node(),
        "ps_version": "",
        "status": "success" if status.get("success") else "failed",
        "error_message": error_message,
        "warnings": json.dumps(warnings, ensure_ascii=False) if warnings else "",
        "processing_ms": status.get("duration_ms", 0),
    }


def diagnostic_event(cfg: ClientConfig, task_dir: Path, task_id: str, status: dict,
                     error_message: str = "") -> dict:
    """把一次终态生成映射为稳定诊断事件。

    事件 ID 优先用任务目录中的 attempt_key：离线重送和进程重启都能得到
    同一个值，服务端据此幂等。错误码来自 worker/core，只有缺少字段时才
    按终态兜底，不在服务端解析中文报错。
    """
    params = read_json(task_dir / "params.json") or {}
    from . import __version__

    state = status.get("state", "")
    if state == "cancelled":
        outcome, phase, default_code = "cancelled", "unknown", "CLIENT.CANCELLED"
    elif state in ("uncertain", "timeout"):
        outcome, phase, default_code = "interrupted", "render", "CLIENT.RESULT_UNKNOWN"
    elif state == "done" and status.get("success"):
        outcome, phase, default_code = "succeeded", "deliver", ""
    elif state == "error":
        outcome, phase, default_code = "faulted", "replace", "CLIENT.WORKER_EXCEPTION"
    else:
        outcome, phase, default_code = "faulted", "render", "RENDER.UNKNOWN"
    event_id = str(params.get("attempt_key") or task_id or "").replace("-", "")
    if len(event_id) != 32 or any(c not in "0123456789abcdef" for c in event_id.lower()):
        import hashlib
        event_id = hashlib.md5((task_id or str(task_dir)).encode("utf-8")).hexdigest()
    phase = status.get("phase") or phase
    return {
        "event_id": event_id,
        "task_id": task_id,
        "job_key": str(params.get("job_key") or ""),
        "employee_name": cfg.employee_name,
        "machine": platform.node(),
        "outcome": outcome,
        "phase": phase,
        "error_code": status.get("error_code") or default_code,
        "message": error_message or status.get("message", ""),
        "retryable": bool(status.get("retryable", False)),
        "uncertain": outcome == "interrupted",
        "client_version": str(params.get("client_version") or getattr(cfg, "version", "") or ""),
        "sidecar_version": __version__,
        "ps_version": _safe_ps_version(cfg),
        "template_name": params.get("template_name", ""),
        "journal_name": params.get("journal_name", ""),
        "partner_name": params.get("partner_name", ""),
        "template_version": status.get("template_version", ""),
        "duration_ms": int(status.get("duration_ms") or 0),
        "started_at": params.get("attempt_at", ""),
    }


def _safe_ps_version(cfg: ClientConfig) -> str:
    try:
        from .ps_info import _resolve_ps
        return _resolve_ps(cfg).version
    except Exception:  # noqa: BLE001 - 诊断采集不能影响主流程
        return ""


def submit_diagnostic(cfg: ClientConfig, event: dict, client_factory, record_id=None) -> dict:
    """独立队列上报诊断；网络失败暂存，永远不阻塞出图结果。

    与图片队列分开存到 diagnostics/，避免诊断积压拖住成品补传，或被
    成品队列的 5 次死信规则一起删掉。
    """
    from . import settler
    if record_id:
        event = {**event, "record_id": record_id}
    path = settler.app_data_dir() / "diagnostics" / f"{event['event_id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        stored = {
            **event,
            "server_url": cfg.server_url.rstrip("/"),
            "employee_name": cfg.employee_name,
        }
        from .worker import write_json_atomic

        write_json_atomic(path, stored)
    from . import server_config

    if not server_config.configured(cfg):
        # 未配置服务器：只留本地，等配置后由 flush_diagnostics 补传
        return {"queued": True}
    try:
        client_factory(cfg).report_generation_event(event)
        path.unlink(missing_ok=True)
        return {"queued": False}
    except Exception as exc:  # noqa: BLE001 - 诊断上报不能改变业务结果
        status = getattr(exc, "status", 0)
        if status in {400, 409, 422}:
            rejected = path.with_suffix(".json.rejected")
            try:
                os.replace(path, rejected)
            except OSError:
                pass
            logger.warning("诊断事件被服务端永久拒绝，留档不重试: %s", getattr(exc, "message", exc))
            return {"queued": False, "rejected": True}
        logger.info("诊断事件已本地保存，稍后补传: %s", getattr(exc, "message", exc))
        return {"queued": True}


def flush_diagnostics(cfg: ClientConfig, client_factory) -> dict:
    """把本地尚未送达的诊断事件按文件顺序补传；单批最多 50 条。"""
    from . import settler
    root = settler.app_data_dir() / "diagnostics"
    if not root.is_dir():
        return {"sent": 0, "remaining": 0}
    from . import server_config

    if not server_config.configured(cfg):
        return {"sent": 0, "remaining": len(list(root.glob("*.json")))}
    sent = 0
    files = sorted(root.glob("*.json"))
    client = client_factory(cfg) if files else None
    attempted = 0
    for path in files:
        if attempted >= 50:
            break
        next_retry = path if path.name.startswith("~retry-") else path.with_name("~retry-" + path.name)
        try:
            event = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(event, dict):
                raise ValueError
            # 旧版诊断条目没有目标字段；它们创建时永远写当前数据目录，
            # 为兼容不能直接丢弃。新条目严格按服务器与员工隔离。
            # 本机模式产生的条目 target=''：配置服务器后与队列同口径，自动补传。
            target = event.get("server_url")
            owner = event.get("employee_name")
            if target and target != cfg.server_url.rstrip("/"):
                continue
            if owner and owner != cfg.employee_name:
                continue
            attempted += 1
            task_id = event.get("task_id")
            record_id = None
            if task_id:
                folder = settler.task_paths.task_dir(settler.app_data_dir(), task_id)
                receipt = read_json(folder / "delivery.json") if folder else None
                record_id = (receipt or {}).get("record_id")
            if record_id:
                event["record_id"] = record_id
            outgoing = {
                key: value for key, value in event.items()
                if key not in ("server_url",)
            }
            client.report_generation_event(outgoing)
            path.unlink(missing_ok=True)
            sent += 1
        except (ValueError, TypeError, json.JSONDecodeError):
            # 损坏条目不能永久堵住后面的诊断；原文件留作 .bad 证据。
            try:
                os.replace(path, path.with_suffix(".json.bad"))
            except OSError:
                break
            continue
        except OSError:
            break
        except Exception as exc:  # noqa: BLE001 - 队列保留，等待下次
            if getattr(exc, "status", 0) in {400, 409, 422}:
                try:
                    os.replace(path, path.with_suffix(".json.rejected"))
                except OSError:
                    pass
                continue
            # 失败文件移到队尾，避免同一批只重试队头 50 条时把后面的新
            # 诊断永久饿死。
            try:
                os.replace(path, next_retry)
            except OSError:
                pass
            break
    return {"sent": sent, "remaining": len(list(root.glob("*.json")))}


def submit_fields(
    cfg: ClientConfig,
    fields: dict,
    image_path_str: str,
    success: bool,
    client_factory,
    task_id: str = "",
) -> dict:
    """把一条记录上报服务器；网络问题进离线队列，不让员工白干。

    返回与旧版 /export 相同形状的响应负载（前端 ExportOk 直接吃这份）。
    """
    image_path = Path(image_path_str) if image_path_str else None
    context = {"cfg": cfg, "task_id": task_id}

    if not success:
        # 运行失败只属于诊断事件。投稿接口会拒绝 failed；再把它塞进 pending
        # 只会制造每轮 422 的毒条目。settler 在此前已独立提交诊断事件。
        return {
            "ok": False,
            "error": fields.get("error_message") or "生成失败",
            "uploaded": False,
            "queued": False,
            "dead_lettered": False,
        }

    uploaded, queued, upload_message, record_id, duplicate = False, False, "", None, False
    dead_lettered = False

    # 未配置服务器 = 仅本机使用：不发起任何网络请求（空地址/出厂回环值
    # 只会白等超时或打到员工自己的电脑），直接入队，配置后自动补传。
    from . import server_config

    configured = server_config.configured(cfg)
    # 客户端按需创建：本机模式一个网络对象都不建
    client = client_factory(cfg) if configured or not success else None

    if success and not configured:
        if not image_path or not image_path.is_file() or not image_path.stat().st_size:
            message = "图片缺失或为空，记录未保存。请恢复原文件后重新上传。"
            queue.enqueue_dead(fields, image_path_str, message, **context)
            return {
                "ok": False, "error": message, "dead_lettered": True, "uploaded": False,
                "queued": False,
                "image_path": image_path_str, "image_name": image_path.name if image_path else "",
            }
        queue.enqueue(fields, str(image_path) if image_path else None, **context)
        return {
            "ok": True,
            "image_path": image_path_str,
            "image_name": image_path.name if image_path else "",
            "warnings": fields.get("warnings") or [],
            "uploaded": False,
            "queued": True,
            "dead_lettered": False,
            "duplicate": False,
            "record_id": None,
            "upload_message": "未连接服务器：成品和记录已保存在本机，到「设置 → 连接」填好地址和密钥后自动上传",
        }

    # 上传前先按服务端公布的上限拦一刀，避免白传 64MB 后再拿 413。
    if not image_path or not image_path.is_file() or not image_path.stat().st_size:
        message = "图片缺失或为空，记录未上传。请恢复原文件后重新上传。"
        queue.enqueue_dead(fields, image_path_str, message, **context)
        return {
            "ok": False, "error": message, "dead_lettered": True, "uploaded": False,
            "image_path": image_path_str, "image_name": image_path.name if image_path else "",
        }
    if image_path:
        size = image_path.stat().st_size
        limit = client.upload_limit_bytes()
        if size > limit:
            limit_mb = client.upload_limit_mb()
            size_mb = size / 1024 / 1024
            upload_message = (
                f"成品图 {size_mb:.1f}MB，超过服务器允许的 {limit_mb:.0f}MB，本次未上传。"
                "成品已留档并转入“需处理”；请降低导出质量或画布尺寸后重新生成，或联系主管。"
            )
            logger.warning(
                "成品图超过上传上限，已拦下: %s (%.1fMB > %.1fMB)",
                image_path,
                size_mb,
                limit_mb,
            )
            queue.enqueue_dead(fields, str(image_path), upload_message, **context)
            return {
                "ok": True,
                "image_path": str(image_path),
                "image_name": image_path.name,
                "uploaded": False,
                "queued": False,
                "dead_lettered": True,
                "duplicate": False,
                "upload_message": upload_message,
                "record_id": None,
            }

    try:
        record = client.submit_record(fields, image_path)
        uploaded = True
        record_id = record.get("id")
    except ServerError as e:
        upload_message = e.message
        if e.status == 409 and e.payload.get("duplicate") is True:
            # 服务端已有同一条记录 = 上一次其实报成功了，只是本地没来得及写
            # result.json（进程被杀 / 断电）。这不是错误，必须算已结算，
            # 否则每轮扫描都会再试一次，永远收不了尾。
            duplicate = True
            data = e.payload.get("data")
            same_label = e.payload.get("same_attempt")
            same_attempt = same_label is True
            if isinstance(data, dict) and type(data.get("id")) is int:
                record_id = data["id"]
            if record_id is None and same_label is True:
                # 没有原记录编号就无法证明这条任务已经入库，不能按“已结算”
                # 静默收尾；保留本地证据并进入待处理，等待人工核对。
                reason = "服务器返回重复但未确认原记录编号，记录未按已同步处理"
                queue.enqueue_dead(fields, str(image_path), reason, **context)
                return {
                    "ok": False, "error": reason, "uploaded": False, "queued": False,
                    "dead_lettered": True, "duplicate": False,
                    "record_id": None,
                }
            if e.payload.get("code") == "RECORD.IDEMPOTENCY_CONFLICT":
                # 同一任务标识却提交了不同内容：这不是同一条记录的幂等重放。原始记录仍应留在
                # 死信供主管核对，不能让员工看到“已同步”后以为数据一致。
                reason = "服务器已有同业务键的其它记录；本次内容不同，请核对后再处理"
                queue.enqueue_dead(fields, str(image_path), reason, **context)
                return {
                    "ok": False, "error": reason, "uploaded": False, "queued": False,
                    "dead_lettered": True, "duplicate": False,
                    "record_id": record_id,
                }
            if e.payload.get("deleted") is True:
                reason = "服务器原记录已移入回收站；本次未重新入账，请核对后再处理"
                queue.enqueue_dead(fields, str(image_path), reason, **context)
                return {
                    "ok": False, "error": reason, "uploaded": False, "queued": False,
                    "dead_lettered": True, "duplicate": False, "record_id": record_id,
                }
            image_on_server = data.get("has_image") is True if isinstance(data, dict) else False
            # 旧服务端 409 只带 id，不重复拿原图上传；单独查询详情确认。
            # 核对失败不等于记录不存在，但提示必须区分“已确认有图”和“未确认”。
            image_known = isinstance(data, dict) and "has_image" in data
            if record_id and not image_known:
                probe = getattr(client, "has_image", None)
                if probe is not None:
                    try:
                        image_on_server = bool(probe(record_id))
                    except Exception:  # noqa: BLE001 - 核对失败不改变已入库结论
                        image_on_server = False
            if same_attempt or record_id:
                upload_message = (
                    "服务器已有这条记录，原图已保留，本次未替换"
                    if image_on_server
                else (
                    "服务器已有这条记录，但未能确认原图；请核对服务器图片"
                    if same_attempt or record_id else e.message
                )
                )
            logger.info("记录此前已上报成功，补记结算标记: %s", e.message)
        elif e.status in queue.DISCARD_STATUS:
            reason = f"HTTP {e.status}: {e.message}"
            queue.enqueue_dead(fields, str(image_path), reason, **context)
            dead_lettered = True
            upload_message = f"图片已保存，同步需要处理：{reason}"
        elif e.status == 413:
            # 413 是"这个文件永远传不上去"，不是临时环境问题。
            # 直接落死信留档，绝不留在 pending，否则会堵住后面所有记录。
            reason = f"HTTP 413: {e.message}"
            if image_path:
                queue.enqueue_dead(fields, str(image_path), reason, **context)
            dead_lettered = True
            upload_message = (
                f"成品图超过服务器上传上限（{e.message}），本次未上传，已在本地留档。"
                "请降低导出质量或画布尺寸后重新生成；后续记录不会被它卡住。"
            )
            logger.warning("记录因 413 转入死信: %s", reason)
        else:
            # 401/403/404/429/5xx 都不是"这条数据有问题"，而是配置或环境问题
            # （Key 轮换没同步、地址指向旧版本、被限流、服务端故障）。
            # 旧版在这里直接丢弃不排队——员工看到"生成失败"，图其实已经生成，
            # 这条记录永久消失。现在落队列并标受阻，配置修好后自动补传。
            blocked_reason = ""
            if e.status in queue.BLOCKING_STATUS or e.status == 429:
                blocked_reason = f"HTTP {e.status}: {e.message}"
            queue.enqueue(
                fields,
                str(image_path) if image_path else None,
                blocked_reason=blocked_reason,
                **context,
            )
            queued = True
            upload_message = (
                f"服务器暂时无法接收（{e.status}）：{e.message}，记录已存本地，"
                "修好配置或服务恢复后自动补传"
            )

    # 这里不补传离线队列：本函数跑在结算路径上（前端轮询 /export/status、后台 15 秒
    # 扫描、启动对账都走它），积压一多整批补传会把状态查询拖住；补传抛异常还会
    # 把刚上传成功的这条记录标成"未结算"。补传另有三个触发点（主窗启动、60 秒
    # 轮询、手动按钮），不缺这一处。
    return {
        "ok": True,
        "image_path": str(image_path) if image_path else "",
        "image_name": image_path.name if image_path else "",
        "uploaded": uploaded,
        "queued": queued,
        "dead_lettered": dead_lettered,
        # 幂等补记：服务端已有记录，等同于 uploaded
        "duplicate": duplicate,
        "upload_message": upload_message,
        "record_id": record_id,
    }
