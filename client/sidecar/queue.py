"""离线队列（落地 + 死信），补传执行在 queue_flush

网络断了不应该让员工白干一遍：生成成功的记录先落本地，
下次启动或下次生成成功时按顺序补传。

死信处理：如果队头记录是"永久失败"（服务端每次都 500，比如图片文件
已被手动删掉），重试永远不会成功，还会堵住后面所有正常记录。所以
每条记录带失败计数，累计 5 次转入 dead/ 目录留档，队列继续走。

成品图不再只记路径：入队时复制一份到 image_buffer（见该模块说明）。补传时
优先用副本，两边都找不到就**不提交**、整条转死信——旧版会让 api_client 不带
文件提交，服务端落一条没图的记录，界面还显示已同步。

拒绝码分三类（2026-10-24 修：原来把所有 4xx 一律当"业务拒绝"删掉，
换 API Key / 服务器地址填错时会把整批积压静默删除，界面上还显示成补传成功）：
  - DISCARD_STATUS（400/409/422）：停止自动重试，未确认重复的成品转入需处理
  - BLOCKING_STATUS（401/403/404）：记录没错，是环境/配置问题（Key 轮换没同步、
    地址指向旧版本）→ **保留**并标 blocked，等人修好配置后下次 flush 自动补上
  - 429 与其他未预期的 4xx：保留，本轮停止（服务端在限流/我们不认识的拒绝）
三个集合的定义和用法都在 queue_flush，这里只是按老习惯转出来给调用方用。
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from datetime import datetime
from pathlib import Path

from . import image_buffer
from .config import DATA_DIR, QUEUE_DIR, load_config
# 补传实现拆到 queue_flush（原因见那个模块的说明）；常量照旧从这里取，
# reporter / 测试一直在用 queue.DISCARD_STATUS 这种写法。
from .queue_flush import (  # noqa: F401
    BLOCKING_STATUS,
    CONSECUTIVE_5XX_LIMIT,
    DISCARD_STATUS,
    MAX_ATTEMPTS,
    flush,
)

logger = logging.getLogger(__name__)

DEAD_DIR = DATA_DIR / "dead"


def _ensure() -> None:
    QUEUE_DIR.mkdir(parents=True, exist_ok=True)


def _dead_dir() -> Path:
    DEAD_DIR.mkdir(parents=True, exist_ok=True)
    return DEAD_DIR


def _buffer_image(image_path: str | None, item_id: str) -> Path | None:
    """入队时把成品图复制一份。复制不了不阻断入队，flush 时退回用原路径。"""
    raw = (image_path or "").strip()
    if not raw:
        return None
    source = Path(raw)
    if not source.is_file() or not source.stat().st_size:
        # 记录生成完就被挪走了：没有图可复制。照常入队，flush 时按"缺图"转死信
        logger.warning("入队时成品图已不在，无法复制补传缓冲: %s", raw)
        return None
    return image_buffer.store(source, item_id)


def belongs(item: dict, cfg) -> bool:
    from . import server_config

    # 仅本机使用期间产生的记录 server_url=''：首次配置服务器后直接视为
    # 当前员工的待补传，自动上传；不需要员工再手动"核对并转移"。
    if not item.get("server_url") and server_config.configured(cfg):
        return item.get("fields", item).get("employee_name") == cfg.employee_name
    return (item.get("server_url") == cfg.server_url.rstrip("/")
            and item.get("fields", item).get("employee_name") == cfg.employee_name)


def scoped(paths, cfg):
    return [p for p in paths if belongs(load(p) or {}, cfg)]


def enqueue(fields: dict, image_path: str | None, blocked_reason: str = "", *,
            cfg=None, task_id="", dead_reason="") -> Path:
    """记录入队。blocked_reason 非空表示"环境问题导致暂时传不上去"（如 401），
    界面据此提示员工去检查设置，而不是显示成正常待补传。"""
    _ensure()
    item_id = f"{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}"
    cfg = cfg or load_config()
    fields = {"employee_name": cfg.employee_name, **fields}
    payload = {"fields": fields, "image_path": image_path, "created_at": datetime.now().isoformat(),
               "server_url": cfg.server_url.rstrip("/"), "task_id": task_id}
    buffered = _buffer_image(image_path, item_id)
    if buffered is not None:
        payload["buffered_image"] = str(buffered)
    if blocked_reason:
        payload["blocked"] = True
        payload["blocked_reason"] = blocked_reason
        payload["blocked_at"] = datetime.now().isoformat()
    path = QUEUE_DIR / f"{item_id}.json"
    if dead_reason:
        to_dead(path, payload, dead_reason)
        if not (DEAD_DIR / path.name).exists():
            raise OSError("未能保存需处理的记录")
        return DEAD_DIR / path.name
    rewrite(path, payload)
    logger.info("记录已进入离线队列: %s%s", path.name, "（受阻）" if blocked_reason else "")
    return path


def enqueue_dead(fields: dict, image_path: str | None, reason: str, **context) -> None:
    """首次上报就遇到永久失败（如 413）时，直接落死信留档。

    不留在 pending：否则每一轮补传都会先撞上它，后面的正常记录永远发不出去。
    """
    enqueue(fields, image_path, dead_reason=reason, **context)


def pending() -> list[Path]:
    _ensure()
    return sorted(QUEUE_DIR.glob("*.json"))


def blocked_items(cfg=None) -> list[dict]:
    """被环境/配置拦住的积压（401/403/404）。界面必须显示出来——
    否则员工看到"待补传 N 条"永远不减少，却不知道原因在设置里。"""
    out = []
    for path in pending():
        item = load(path)
        if item and item.get("blocked") and (cfg is None or belongs(item, cfg)):
            out.append({"name": path.name, "reason": item.get("blocked_reason", "")})
    return out



def dead_letters() -> list[Path]:
    if not DEAD_DIR.exists():
        return []
    return sorted(DEAD_DIR.glob("*.json"))


def load(path: Path) -> dict | None:
    try:
        item = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(item, dict) or not isinstance(item.get("fields", {}), dict):
            return None
        raw = item.get("buffered_image")
        if isinstance(raw, str) and raw and not Path(raw).is_file() and Path(raw).stem == path.stem:
            for directory in (image_buffer.BUFFER_DIR, DEAD_DIR):
                candidate = directory / Path(raw).name
                if candidate.is_file():
                    item["buffered_image"] = str(candidate)
                    break
        return item
    except (OSError, ValueError) as e:
        logger.error("离线记录损坏，跳过 %s: %s", path.name, e)
        return None


def remove(path: Path, item: dict | None = None) -> None:
    """成功补传或业务拒绝后删除。损坏文件的留档走 to_dead。

    顺手删掉缓冲里的成品图：记录已经落地了，副本留着只会白占磁盘。
    """
    path.unlink(missing_ok=True)
    if item:
        image_buffer.discard(item)


def empty_result(cfg=None) -> dict:
    """没做补传时给界面的空结果。形状必须和 flush() 完全一致——
    少一个字段前端拿到的是 undefined，比报错更难查。"""
    return {
        "sent": 0,
        "skipped": 0,
        "lost": 0,
        "remaining": len(scoped(pending(), cfg) if cfg else pending()),
        "dead": len(scoped(dead_letters(), cfg) if cfg else dead_letters()),
        "blocked": len(blocked_items(cfg)),
        "block_reason": "",
    }


def rewrite(path: Path, item: dict) -> None:
    """更新失败计数等元数据。写坏也不至于丢记录：tmp + 原子替换。"""
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(item, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _transfer(path: Path, target: Path, item: dict, images: Path) -> None:
    if target.exists():
        raise FileExistsError(target)
    updated = item.copy()
    old_image = image_buffer.stage_copy(updated, images, path.stem)
    existing = path.exists()
    try:
        rewrite(path if existing else target, updated)
    except OSError:
        if old_image:
            image_buffer.discard(updated)
        raise
    if existing:
        os.replace(path, target)
    if old_image:
        try:
            old_image.unlink(missing_ok=True)
        except OSError:
            logger.warning("旧图片副本待清理：%s", old_image)


def to_dead(path: Path, item: dict, reason: str) -> None:
    item["dead_reason"] = reason
    item["dead_at"] = datetime.now().isoformat()
    try:
        _transfer(path, _dead_dir() / path.name, item, DEAD_DIR)
        logger.error("离线记录转死信 %s（原因: %s）", path.name, reason)
    except OSError:
        logger.exception("死信转移失败，保留原记录 %s", path.name)
        raise


def retry_dead(cfg=None) -> dict:
    from .queue_flush import _FLUSH_LOCK

    with _FLUSH_LOCK:
        return _retry_dead(cfg)


def _retry_dead(cfg) -> dict:
    restored = failed = 0
    for path in dead_letters():
        item = load(path)
        if item is None or not item.get("fields"):
            failed += 1
            continue
        if cfg and not belongs(item, cfg):
            continue
        item.pop("failures", None)
        item.pop("dead_reason", None)
        item.pop("dead_at", None)
        try:
            _ensure()
            _transfer(path, QUEUE_DIR / path.name, item, image_buffer.BUFFER_DIR)
            restored += 1
        except OSError as e:
            logger.error("死信恢复失败 %s: %s", path.name, e)
            failed += 1
    if restored:
        logger.info("已把 %d 条死信搬回队列待重试", restored)
    return {"restored": restored, "failed": failed, "dead": len(dead_letters())}
