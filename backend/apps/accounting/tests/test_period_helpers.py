"""26 Dec 2026 (Roadmap #52): the period helpers every app's tests rely on."""
from datetime import date

from apps.accounting.models import AccountingPeriod
from apps.organizations.models import Organization
from django.test import TestCase

from .period_helpers import seed_periods_covering, seed_year


class PeriodHelperTests(TestCase):

    def setUp(self):
        self.org = Organization.objects.create(name="Bengkel Period Helper")

    def _months(self):
        return list(
            AccountingPeriod.objects.filter(organization=self.org)
            .order_by("year", "month").values_list("year", "month")
        )

    def test_range_crosses_the_year_boundary_without_gaps(self):
        seed_periods_covering(self.org, date(2026, 11, 30), date(2027, 2, 1))
        self.assertEqual(self._months(), [(2026, 11), (2026, 12), (2027, 1), (2027, 2)])

    def test_seed_year_twice_gives_exactly_twelve_months(self):
        seed_year(self.org, 2026)
        seed_year(self.org, 2026)
        self.assertEqual(self._months(), [(2026, month) for month in range(1, 13)])

    def test_existing_closed_period_is_left_closed(self):
        seed_year(self.org, 2026)
        AccountingPeriod.objects.filter(organization=self.org, month=1).update(is_closed=True)
        seed_year(self.org, 2026)
        self.assertTrue(AccountingPeriod.objects.get(organization=self.org, year=2026, month=1).is_closed)

    def test_start_after_end_is_refused(self):
        with self.assertRaises(ValueError):
            seed_periods_covering(self.org, date(2027, 1, 2), date(2027, 1, 1))
