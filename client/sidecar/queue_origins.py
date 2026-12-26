"""按员工列出未绑定和旧地址积压；只在明确确认后修改归属。"""

from collections import Counter

from . import queue, settler, task_paths
from .queue_flush import _FLUSH_LOCK
from .worker import read_json, write_json_atomic


def _candidates(cfg):
    if not cfg.employee_name or not cfg.server_url:
        return
    for path in queue.pending() + queue.dead_letters():
        item = queue.load(path)
        if item and item.get("fields", {}).get("employee_name") == cfg.employee_name and not queue.belongs(item, cfg):
            yield path, item, None
    for task_id in settler.unsettled_task_ids():
        folder = task_paths.task_dir(settler.app_data_dir(), task_id)
        if folder:
            params = read_json(folder / "params.json") or {}
            if params.get("employee_name") == cfg.employee_name and not queue.belongs(params, cfg):
                yield folder / "params.json", params, folder


def origins(cfg):
    counts = Counter(item.get("server_url") or "" for _, item, _ in _candidates(cfg))
    return [{"source": source, "count": count} for source, count in counts.items()]


def reassign(cfg, data):
    if (not isinstance(data, dict) or data.get("employee") != cfg.employee_name
            or data.get("target") != cfg.server_url or not isinstance(data.get("source"), str)
            or data.get("confirmed") is not True):
        raise ValueError("请重新核对员工及目标服务器")
    if not _FLUSH_LOCK.acquire(blocking=False):
        raise ValueError("正在补传，请稍后再试")
    try:
        rows = [row for row in _candidates(cfg) if (row[1].get("server_url") or "") == data["source"]]
        if not rows or len(rows) != data.get("count"):
            raise ValueError("积压已变化，请刷新后重新确认")
        for path, item, folder in rows:
            item["server_url"] = cfg.server_url.rstrip("/")
            if folder is None:
                for key in ("blocked", "blocked_reason", "blocked_at", "failures"):
                    item.pop(key, None)
                queue.rewrite(path, item)
            else:
                if not settler._claim(str(folder)):
                    raise ValueError("任务正在结算，请刷新后重试")
                try:
                    if not (folder / "result.json").exists():
                        write_json_atomic(path, item)
                finally:
                    settler._unclaim(str(folder))
        return len(rows)
    finally:
        _FLUSH_LOCK.release()
