"""任务结算：把跑完的生成任务落成「服务器记录」或「离线队列」

为什么不再由 /export/status 顺手上报（2026-10-24 修）：
    上报是这个接口的副作用，意味着**只有前端还在轮询时记录才会进服务器**。
    员工点完「生成录用」之后只要发生下面任何一件事，这条记录就永久消失：
      - 生成还在跑，他把软件退了（Tauri 退出会 kill sidecar）
      - 前端组件卸载 / fetch 抛错，轮询链断掉（busy 一解除就再也不问）
      - 切到别的窗口，页面被销毁
    图躺在输出目录里，后台一条记录都没有，月底结算时才发现少了一批，
    而这时已经查不出是谁、做的哪篇。

现在的分工（三条路都走同一个幂等函数）：
    - 员工还在看着：/export/status 同步结算，成功文案照旧立刻回给前端
    - 前端没人轮询：后台线程每 15 秒扫一遍 executions/，替他把账结了
    - 软件被关掉：下次启动立刻扫一遍（启动对账），上一轮的账先补齐

"结算"的定义：记录进了服务器，**或者**进了离线队列（queue/ 里有完整字段 +
图片路径）。两者都算"不会丢"，都写 result.json 当已结算标记；两个都失败了
才不写，留给下一轮重试。result.json 同时是 /export/status 的响应缓存。
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

from . import parent_watch, queue, task_paths
from .config import app_data_dir, load_config
from .config_schema import ClientConfig
from .ps_info import _resolve_ps
from .reporter import diagnostic_event, flush_diagnostics, record_fields, submit_diagnostic, submit_fields
from .output_backup import copy_to_backup
from .task_result import read_result, unsettled_payload
from .timeout import HARD_TIMEOUT_S
from .worker import read_json, write_json_atomic, write_terminal_if_absent

logger = logging.getLogger(__name__)

# 后台兜底扫描间隔：前端不轮询时靠它把账结掉
SETTLE_INTERVAL_S = 15.0
# 只有「结束超过这么久还没结算」才算待补报，避免把刚跑完、正在结算的算进去
UNSYNCED_MIN_AGE_S = 60.0

_CLAIM_LOCK = threading.Lock()
_INFLIGHT: set[str] = set()
_START_LOCK = threading.Lock()
_STARTED = False


# ========== 结算 ==========
def _build_payload(
    cfg: ClientConfig, task_dir: Path, task_id: str, status: dict, client_factory
) -> dict:
    """worker 终态 -> 前端负载（同时是 result.json 的内容）"""
    state = status.get("state")

    if state == "cancelled":
        # 员工自己点的取消，不是失败：绝不能上报一条 failed 记录。
        # 报了的话"今日失败数"里会多出一条查不出原因的记录，成功率
        # 被无端拉低，而真正的原因是"他不想等了"。
        payload = {"ok": False, "cancelled": True, "error": status.get("message", "已取消")}
        submit_diagnostic(cfg, diagnostic_event(cfg, task_dir, task_id, status), client_factory)
    elif state == "uncertain":
        payload = {"ok": False, "error": status.get("message", "结果未知"), "uncertain": True}
        submit_diagnostic(cfg, diagnostic_event(cfg, task_dir, task_id, status), client_factory)
    elif state == "timeout":
        # 硬超时：和 uncertain 同一类"我们不知道结果"——图有可能已经导出来了，
        # 只是 PS 卡在收尾那一步。报成 failed 会让失败率里多一条可能假的数据，
        # 而真正需要员工做的是去输出目录看一眼。
        payload = {
            "ok": False,
            "error": status.get("message", "生成超时已中止"),
            "uncertain": True,
            "timeout": True,
            "warnings": list(status.get("warnings") or []),
        }
        submit_diagnostic(cfg, diagnostic_event(cfg, task_dir, task_id, status), client_factory)
    elif state == "error" or not status.get("success"):
        # 异常退出（worker 抛错）和"跑完了但没成功"都要入库：
        # 前者以前没人报，客户端整体坏掉时后台一片安静
        error = status.get("message") or ("生成模块异常" if state == "error" else "生成失败")
        # 非成功尝试不再进入投稿表；保留与旧界面兼容的失败负载，
        # 运行事实单独进入诊断队列。
        diagnostic = submit_diagnostic(
            cfg, diagnostic_event(cfg, task_dir, task_id, status, error), client_factory
        )
        payload = {"ok": False, "uploaded": False, "queued": False, "dead_lettered": False,
                   "error": error, "diagnostic_queued": diagnostic["queued"]}
        payload["warnings"] = status.get("warnings", [])
    else:
        # 本机可选备份先复制；失败作为 warning 一并进入这条成功投稿。
        # 不能先上传成功再补一条“额外成功事件”，那会把一次生成算成两次。
        backup_warning = None
        params = read_json(task_dir / "params.json") or {}
        if status.get("state") == "done" and status.get("success") and params.get("backup_enabled"):
            backup_warning = _backup_once(task_dir, params, status)
            if backup_warning:
                status = {
                    **status,
                    "warnings": [*(status.get("warnings") or []), backup_warning],
                }
        fields = record_fields(cfg, task_dir, status, "")
        # 用识别出的路径取版本，而不是只认设置里手填的那个：
        # 手填为空时以前这里永远写不出 ps_version，报障时查不到是哪一版
        fields["ps_version"] = _resolve_ps(cfg).version
        for field in ("template_version", "duration_ms", "journal_name", "template_name"):
            payload_value = fields.get(field)
            if payload_value not in (None, ""):
                status.setdefault(field, payload_value)
        payload = submit_fields(
            cfg, fields, status.get("image_path", ""), success=True, client_factory=client_factory, task_id=task_id
        )
        payload["warnings"] = [*(payload.get("warnings") or []), *(status.get("warnings") or [])]
        payload["duration_ms"] = status.get("duration_ms", 0)
        # 成功事件与刚入账的录用记录建立关联；首次失败事件若更早送达，
        # 服务端在同一 event_id 重送时只补 record_id，不重复计异常。
        submit_diagnostic(
            cfg, diagnostic_event(cfg, task_dir, task_id, status), client_factory,
            record_id=payload.get("record_id"),
        )

    payload["task_id"] = task_id
    payload["finished"] = True
    flush_diagnostics(cfg, client_factory)
    return payload


def _backup_once(task_dir: Path, params: dict, status: dict) -> str | None:
    try:
        marker = task_dir / "backup.done"
        if marker.exists():
            return None
        _, error = copy_to_backup(
            Path(status.get("image_path") or ""), params.get("backup_dir", ""),
            params.get("work_date"), params.get("partner_name"), params.get("template_name"),
        )
        if not error:
            marker.touch()
        return error
    except Exception:  # noqa: BLE001 - 额外副本不能改变原任务的上传回执
        logger.exception("本机自动备份异常")
        return "自动备份未能确认，请核对备份目录"


def _claim(key: str) -> bool:
    """同一任务只允许一个线程在结算（前端轮询与后台线程会同时看到它）

    占用权按**目录**记而不是任务 id：任务 id 只是时间戳+随机后缀，
    不同数据目录下重名时不认这个键就会互相卡死（真实踩过：测试里
    上一次运行的残留线程把新任务的 id 占住了，新任务永远结算不了）。
    """
    with _CLAIM_LOCK:
        if key in _INFLIGHT:
            return False
        _INFLIGHT.add(key)
        return True


def _unclaim(key: str) -> None:
    with _CLAIM_LOCK:
        _INFLIGHT.discard(key)


def settle_task(task_id: str, client_factory, status: dict | None = None, cfg=None):
    """结算一个任务（幂等）。

    返回：已结算 -> 结果负载（读缓存或本次刚写）
          还没跑完 -> None
          别的线程正在结算 -> None
          worker 结束但记录没落地 -> 带 unsettled=True 的负载（不缓存）
    """
    task_dir = task_paths.task_dir(app_data_dir(), task_id)
    if task_dir is None:
        # 请求带来的 id 不合法：既不存在也不能读，别去拼一条能跑出 executions/ 的路径
        logger.warning("结算收到非法 task_id，已忽略: %r", task_id)
        return None
    if not task_dir.exists():
        # 没有这个任务目录 = 这条 id 指向的任务从来没跑过（或早被清理）。
        # 此时调用方可能塞进来一个 executor 编的 "unknown" 状态，拿它结算会提交
        # 一条**幽灵失败记录**：成功率被扣分，而后台看到的那条失败根本没人做过。
        logger.info("结算忽略不存在的任务: %s", task_id)
        return None
    cfg = cfg or load_config()
    params = read_json(task_dir / "params.json") or {}
    if not queue.belongs(params, cfg):
        return None
    cached = read_result(task_dir)
    if cached is not None:
        return cached
    if status is None:
        status = read_json(task_dir / "status.json")
    if status is None:
        return None
    if not _claim(str(task_dir)):
        return None
    try:
        if not queue.belongs(read_json(task_dir / "params.json") or {}, cfg):
            return None
        # 抢到占用权后再看一眼：等锁期间别的线程可能刚结算完
        cached = read_result(task_dir)
        if cached is not None:
            return cached
        try:
            payload = _build_payload(cfg, task_dir, task_id, status, client_factory)
            # 备份 warn 已并入刚上报的成功记录；result.json 再存一份供界面显示。
            write_json_atomic(task_dir / "result.json", payload)
        except Exception:  # noqa: BLE001 - 记录没落地就绝不能标已结算
            logger.exception("任务结算失败，下一轮重试 task=%s", task_id)
            return unsettled_payload(task_dir, status, task_id)
        logger.info(
            "任务已结算 task=%s state=%s uploaded=%s queued=%s",
            task_id,
            status.get("state"),
            payload.get("uploaded"),
            payload.get("queued"),
        )
        return payload
    finally:
        _unclaim(str(task_dir))


def unsettled_task_ids(min_age_s: float = 0.0, cfg=None) -> list[str]:
    """跑完但还没结算的任务（status.json 有、result.json 没有）"""
    root = app_data_dir() / "executions"
    if not root.is_dir():
        return []
    now = time.time()
    out: list[str] = []
    for task_dir in sorted(root.iterdir()):
        if not task_dir.is_dir():
            continue
        if (task_dir / "result.json").exists():
            continue
        status_path = task_dir / "status.json"
        if not status_path.exists():
            continue  # 还在跑
        try:
            # 负数归零：Windows 上文件 mtime 偶尔比 time.time() 大几微秒，
            # 不夹住的话"刚跑完"的任务会被判成"太新"从而永远不进清单
            age = max(0.0, now - status_path.stat().st_mtime)
        except OSError:
            continue
        if age < min_age_s:
            continue
        if cfg is None or queue.belongs(read_json(task_dir / "params.json") or {}, cfg):
            out.append(task_dir.name)
    return out


def recover_orphaned_tasks(cfg=None) -> int:
    """启动时给上一进程强杀留下的“无终态任务”补上结果未知。

    只有 params.json、没有 status/result 时，任务可能已经出图，也可能尚未
    进入 PS。不能静默跳过，也不能伪造成功/失败；写入 uncertain 后走正常
    诊断与本地 result 文件，员工重启时能看到“请核对成品目录”。
    """
    cfg = cfg or load_config()
    root = app_data_dir() / "executions"
    if not root.is_dir():
        return 0
    recovered = 0
    for task_dir in sorted(root.iterdir()):
        if not task_dir.is_dir() or (task_dir / "result.json").exists():
            continue
        if (task_dir / "status.json").exists():
            continue
        params = read_json(task_dir / "params.json")
        if not isinstance(params, dict) or not queue.belongs(params, cfg):
            continue
        # 只有 params 的任务可能属于另一个仍在运行的 sidecar（正常启动
        # 也会先写 params、再起 worker）。新格式带所属 PID，PID 仍活时不碰；
        # 旧格式没有 PID，只按硬超时预算回收，避免误判刚启动的并发任务。
        owner_pid = params.get("_sidecar_pid")
        try:
            age = time.time() - (task_dir / "params.json").stat().st_mtime
        except OSError:
            continue
        owner_alive = (
            isinstance(owner_pid, int) and owner_pid > 0 and parent_watch.alive(owner_pid)
        )
        if owner_alive and age < HARD_TIMEOUT_S:
            continue
        if not owner_pid and age < HARD_TIMEOUT_S:
            continue
        final = {
            "state": "uncertain",
            "success": False,
            "generated_at": "",
            "template_version": "",
            "image_path": "",
            "message": (
                "上次生成在软件被中断时没有留下终态，结果未知。"
                "请先到成品保存目录核对是否已经生成，再决定是否重试。"
            ),
            "warnings": [],
            "duration_ms": 0,
            "error_code": "CLIENT.RESULT_UNKNOWN",
        }
        try:
            if write_terminal_if_absent(task_dir / "status.json", final):
                recovered += 1
        except (OSError, TimeoutError):
            continue
    return recovered


def settle_pending(client_factory, cfg=None, min_age_s: float = 0.0) -> dict:
    """扫一遍 executions/，把没结算的补上"""
    cfg = cfg or load_config()
    # 诊断队列独立于成品待传队列；服务恢复后即使用户没再生成，也要补发。
    try:
        flush_diagnostics(cfg, client_factory)
    except Exception:  # noqa: BLE001 - 诊断补传不能阻塞成品结算
        logger.warning("诊断事件补传异常", exc_info=True)
    task_ids = unsettled_task_ids(min_age_s, cfg)
    settled = failed = 0
    for task_id in task_ids:
        payload = settle_task(task_id, client_factory, cfg=cfg)
        if payload is None:
            continue  # 另一个线程抢先了
        if payload.get("unsettled"):
            failed += 1
        else:
            settled += 1
    return {"settled": settled, "failed": failed, "remaining": len(unsettled_task_ids(cfg=cfg))}


def _loop(client_factory, interval: float, stop: threading.Event | None) -> None:
    while True:
        # 停机用 Event 而不是 sleep：退出软件时不必等满一个周期
        if stop is not None:
            if stop.wait(interval):
                return
        else:
            time.sleep(interval)
        try:
            recover_orphaned_tasks()
            settle_pending(client_factory)
        except Exception:  # noqa: BLE001 - 后台线程崩了没人会发现，绝不能裸奔
            logger.warning("后台结算异常", exc_info=True)


def start_settler(
    client_factory, interval: float = SETTLE_INTERVAL_S, stop: threading.Event | None = None
) -> bool:
    """启动后台结算（只启动一次）：立刻做启动对账，之后每 interval 秒兜底一次。

    启动对账必须放到后台：服务器连不上时每条记录要等超时，几十条积压会把
    启动卡住几十秒——前端那时只会看到"本机服务启动失败（与主管服务器无关）"。
    """
    global _STARTED
    with _START_LOCK:
        if _STARTED:
            return False
        _STARTED = True

    def first_pass() -> None:
        try:
            recovered = recover_orphaned_tasks()
            result = settle_pending(client_factory)
        except Exception:  # noqa: BLE001
            logger.warning("启动对账异常", exc_info=True)
            return
        if recovered or result["settled"] or result["failed"]:
            logger.info(
                "启动对账：恢复 %d 个无终态任务，补结算 %d 个任务，%d 个待重试，仍有 %d 个未结算",
                recovered,
                result["settled"],
                result["failed"],
                result["remaining"],
            )

    threading.Thread(target=first_pass, name="settler-reconcile", daemon=True).start()
    threading.Thread(
        target=_loop,
        args=(client_factory, interval, stop),
        name="settler-loop",
        daemon=True,
    ).start()
    return True
