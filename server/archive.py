"""年度归档命令行入口：python -m server.archive [run|verify] [year]."""

from __future__ import annotations

import argparse
import logging
from datetime import date

from server.app import create_app
from server.app.config import Config
from server.app.services import archive_service


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="年度归档运行与核验")
    parser.add_argument("action", choices=("run", "verify", "list"), nargs="?", default="run")
    parser.add_argument("year", nargs="?", type=int)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    application = create_app(Config)
    with application.app_context():
        try:
            if args.action == "list":
                for run in archive_service.list_runs():
                    print(f"{run.year}\t{run.status}\t{run.archived_records}/{run.expected_records}")
                return 0
            year = args.year if args.year is not None else date.today().year - 1
            if args.action == "verify":
                result = archive_service.verify_year(year)
                print(result)
                return 0 if not result["errors"] else 1
            run = archive_service.archive_year(year)
            print(f"{run.year}\t{run.status}\t{run.archived_records}/{run.expected_records}")
            return 0 if run.status in (archive_service.RUN_VERIFIED, archive_service.RUN_REVIEW) else 1
        except Exception as exc:  # noqa: BLE001 - CLI 返回明确错误码
            logging.getLogger(__name__).error("%s", exc)
            return 1


if __name__ == "__main__":
    raise SystemExit(main())
