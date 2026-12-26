#!/usr/bin/env python
"""
Run the Django test suite as if today were another date (Roadmap #52).

    pip install -r requirements/test.txt            # once

    python run_suite_at.py                          # next 1 January, 09:00
    python run_suite_at.py --at 2027-01-01T00:30    # any date, optional time
    python run_suite_at.py --at 2027-01-05 apps.purchasing    # one app

Everything after --at goes straight to `manage.py test`. Times are
Asia/Jakarta, like settings.TIME_ZONE. The clock is only changed inside this
process, and Django's own temporary test database is used, so neither your
computer's clock nor your local data is touched.
"""
import argparse
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

SHOP_TIME = ZoneInfo("Asia/Jakarta")


def next_new_year(now):
    return datetime(now.year + 1, 1, 1, 9, 0, tzinfo=SHOP_TIME)


def parse_at(value):
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{value!r} is not YYYY-MM-DD or YYYY-MM-DDTHH:MM")
    if moment.tzinfo is not None:
        raise argparse.ArgumentTypeError("leave the timezone out, times are always Asia/Jakarta")
    if "T" not in value and " " not in value:
        moment = moment.replace(hour=9)
    return moment.replace(tzinfo=SHOP_TIME)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Run the test suite on another calendar date.", allow_abbrev=False,
    )
    parser.add_argument("--at", type=parse_at, default=None, help="YYYY-MM-DD or YYYY-MM-DDTHH:MM")
    options, test_args = parser.parse_known_args(argv)
    moment = options.at or next_new_year(datetime.now(SHOP_TIME))

    try:
        import time_machine
    except ImportError:
        sys.exit("time-machine is missing. Run: pip install -r requirements/test.txt")

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.local")
    print(f"=== Running the suite as if now were {moment:%A %d %B %Y %H:%M} Asia/Jakarta ===", flush=True)

    with time_machine.travel(moment, tick=True):
        from django.core.management import execute_from_command_line
        execute_from_command_line(["manage.py", "test", *test_args])


if __name__ == "__main__":
    main()
