"""次日重新生成昨日终版，纳入快报后补录的记录。"""

from datetime import date, timedelta

from server.app.timeutil import business_today


def patrol(app, today: date | None = None) -> dict:
    from .report import run_daily

    target = (today or business_today()) - timedelta(days=1)
    return run_daily(app, target, final=True)
