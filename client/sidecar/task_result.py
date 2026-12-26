from pathlib import Path

from .worker import read_json


def unsettled_payload(task_dir: Path, status: dict, task_id: str) -> dict:
    """结算失败（磁盘满 / 队列写不进去）时的负载。

    不写 result.json：图片还在，下一轮还要再试一次。但员工必须知道
    "图出来了、记录没存住"，否则他会以为一切正常。
    """
    if not status.get("success") or not status.get("image_path"):
        return {
            "ok": False,
            "finished": True,
            "task_id": task_id,
            "unsettled": True,
            "error": (status.get("message") or "生成失败") + "。本次记录尚未保存，请检查本地磁盘空间。",
        }
    image = Path(status["image_path"])
    return {
        "ok": False,
        "error": (
            "图片已生成，但这次记录没能存下来（本地磁盘或服务异常）。"
            f"图片在：{image}。请先核对成品，清理磁盘空间后等待自动补存，仍未恢复请联系主管。"
        ),
        "unsettled": True,
        "image_path": str(image),
        "image_name": image.name if image.name else "",
        "warnings": status.get("warnings", []),
        "duration_ms": status.get("duration_ms", 0),
        "task_id": task_id,
        "finished": True,
    }


def read_result(task_dir: Path) -> dict | None:
    cached = read_json(task_dir / "result.json")
    if cached is None:
        return None
    return {**cached, **(read_json(task_dir / "delivery.json") or {})}
