"""
Accounting periods for tests: one place, used by every app's tests.

26 Dec 2026 (Roadmap #52). `seed_coa` gives a test organisation the twelve
months of the CURRENT year only. A test that posts to any other date needs
that date's periods too, or it passes all year and fails on 1 January:

  - fixed dates, e.g. date(2026, 8, 9)      -> seed_year(org, 2026)
  - "N days ago", e.g. today - 70 days      -> seed_periods_covering(org, first_date)

Both are safe to call twice and never change a period that already exists.
Check any calendar date with `python run_suite_at.py --at 2027-01-01`.
"""
from datetime import date

from apps.accounting.periods import ensure_period_for_org


def seed_periods_covering(organization, start, end=None):
    """Every month from `start` through `end` (default: today), inclusive."""
    end = end or date.today()
    if start > end:
        raise ValueError(f"start {start} is after end {end}.")
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        ensure_period_for_org(organization, year, month)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


def seed_year(organization, year):
    """All twelve months of one calendar year."""
    seed_periods_covering(organization, date(year, 1, 1), date(year, 12, 31))
