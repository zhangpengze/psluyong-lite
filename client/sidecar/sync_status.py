"""独立于生成、补传和窗口轮询，每分钟发送本机队列快照。"""

import logging
import platform
import threading
import time
from datetime import datetime
from uuid import UUID, uuid4, uuid5

from . import config, queue, settler


def send(client_of):
    from . import server_config

    cfg = config.load_config()
    if not (server_config.configured(cfg) and cfg.api_key and cfg.employee_name.strip()):
        return
    path = config.CONFIG_PATH.with_name("sync-id")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="ascii") as out:
            out.write(uuid4().hex)
    pending = queue.scoped(queue.pending(), cfg)
    unsettled = settler.unsettled_task_ids(min_age_s=settler.UNSYNCED_MIN_AGE_S, cfg=cfg)
    payload = {
        "device": uuid5(UUID(path.read_text(encoding="ascii")), cfg.employee_name.strip()).hex,
        "employee": cfg.employee_name.strip(),
        "machine": platform.node()[:100],
        "pending": len(pending),
        "dead": len(queue.scoped(queue.dead_letters(), cfg)),
        "unsynced": len(unsettled),
    }
    if pending:
        # 文件名不是创建时间的可靠排序依据（跨账号重归属后可出现旧条目
        # 落在后面）；逐条取 created_at，保证最早等待时长准确。
        ages = []
        for path in pending:
            item = queue.load(path)
            if not isinstance(item, dict):
                continue
            try:
                created = datetime.fromisoformat(item["created_at"]).timestamp()
                ages.append(max(0, int(time.time() - created)))
            except (KeyError, TypeError, ValueError, OSError, OverflowError):
                continue
        if ages:
            payload["pending_age"] = min(2147483647, max(ages))
    client_of(cfg).report_sync(payload)


def start(client_of):
    def run():
        while True:
            try:
                send(client_of)
            except Exception as exc:
                logging.getLogger(__name__).debug("同步状态未送达：%s", type(exc).__name__)
            time.sleep(60)

    threading.Thread(target=run, daemon=True, name="sync-status").start()
