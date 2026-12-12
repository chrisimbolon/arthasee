# =============================================================================
# === backend/apps/inventory/tests/test_stock_alerts.py ===
# =============================================================================
"""
12 Dec 2026 — "Stok Perlu Diisi": Part.stock_alert_level, the shop's tier
numbers (Organization.stock_alert_*), and apps/inventory/stock_alerts.py,
the one rule behind ?low_stock=true, stock_summary(), the Ringkasan card
(/api/parts/restock-alerts/) and PartSerializer.alert_threshold.

Replaces HarianReorderCadenceLowStockTests and
StockSummaryHarianExclusionTests (test_inventory.py): the "HARIAN never
alerts" rule they guarded was retired the same day.
"""
from decimal import Decimal

from apps.authentication.models import CustomUser
from apps.organizations.models import Organization, OrganizationMembership
from django.test import SimpleTestCase, TestCase
from rest_framework import status
from rest_framework.test import APITestCase

from .. import reports
from ..models import Part, PartFieldChange
from ..stock_alerts import (AlertThresholds, alert_threshold, needs_restock,
                            needs_restock_filter, needs_restock_q,
                            parts_needing_restock)

L = Part.StockAlertLevel
D = Decimal
MADE = AlertThresholds(mahal=D("0"), sedang=D("2"), cepat_habis=D("5"))


class StockAlertRuleTests(SimpleTestCase):
    """The rule itself, on unsaved parts — no database."""

    CASES = [
        # (level, stock, minimum_stock, expected threshold, alerts?)
        (L.MAHAL,       "0",    "0", "0",  True),
        (L.MAHAL,       "1",    "0", "0",  False),
        (L.MAHAL,       "-2",   "0", "0",  True),
        (L.SEDANG,      "2",    "0", "2",  True),
        (L.SEDANG,      "2.5",  "0", "2",  False),
        (L.SEDANG,      "3",    "9", "2",  False),   # minimum_stock ignored outside CUSTOM
        (L.CEPAT_HABIS, "4.5",  "0", "5",  True),
        (L.CEPAT_HABIS, "5",    "0", "5",  True),
        (L.CEPAT_HABIS, "5.01", "0", "5",  False),
        (L.CUSTOM,      "3",    "5", "5",  True),
        (L.CUSTOM,      "6",    "5", "5",  False),
        (L.CUSTOM,      "0",    "0", "0",  True),    # out of stock always alerts
        (L.CUSTOM,      "1",    "0", "0",  False),
        (L.CUSTOM,      "0",    "-3", "0", True),    # a negative minimum counts as 0
        (L.NOT_STOCKED, "0",    "5", None, False),
        (L.NOT_STOCKED, "-5",   "0", None, False),
    ]

    def test_every_case(self):
        for level, stock, minimum, expected, alerts in self.CASES:
            with self.subTest(level=level, stock=stock, minimum=minimum):
                part = Part(stock_alert_level=level, current_stock=D(stock), minimum_stock=D(minimum))
                threshold = alert_threshold(part, MADE)
                self.assertEqual(threshold, None if expected is None else D(expected))
                self.assertIs(needs_restock(part, MADE), alerts)

    def test_an_unknown_level_never_alerts(self):
        part = Part(stock_alert_level="BOGUS", current_stock=D("0"), minimum_stock=D("5"))
        self.assertIsNone(alert_threshold(part, MADE))
        self.assertFalse(needs_restock(part, MADE))

    def test_reorder_cadence_plays_no_part(self):
        """The retired rule: HARIAN no longer silences an alert."""
        for cadence in [c for c, _ in Part.ReorderCadence.choices] + [""]:
            with self.subTest(cadence=cadence):
                part = Part(stock_alert_level=L.CUSTOM, current_stock=D("0"),
                            minimum_stock=D("0"), reorder_cadence=cadence)
                self.assertTrue(needs_restock(part, MADE))

    def test_a_new_part_starts_as_atur_sendiri(self):
        self.assertEqual(Part().stock_alert_level, L.CUSTOM)


class StockAlertRuleAgreementTests(TestCase):
    """
    needs_restock() (Python) and needs_restock_q() (SQL) state the same rule
    twice. Every level x stock x minimum combination must give the same
    answer both ways — including a shop whose tier numbers were somehow
    saved negative.
    """

    STOCKS = ["-1", "0", "1", "2", "2.5", "3", "5", "6"]
    MINIMUMS = ["0", "3", "-2"]

    def _check(self, org):
        for level in L.values:
            for stock in self.STOCKS:
                for minimum in self.MINIMUMS:
                    Part.objects.create(
                        organization=org, name=f"{level} {stock} {minimum}",
                        stock_alert_level=level, current_stock=D(stock), minimum_stock=D(minimum),
                    )
        org.refresh_from_db()
        thresholds = AlertThresholds.for_organization(org)
        parts = Part.objects.filter(organization=org)
        in_python = {p.id for p in parts if needs_restock(p, thresholds)}
        in_sql = set(parts.filter(needs_restock_q(thresholds)).values_list("id", flat=True))
        self.assertEqual(in_python, in_sql)
        self.assertTrue(in_sql, "the fixture should produce some alerting parts")

    def test_with_mades_defaults(self):
        self._check(Organization.objects.create(name="Agree Default", invoice_code="AGD"))

    def test_with_negative_and_fractional_tier_numbers(self):
        org = Organization.objects.create(name="Agree Odd", invoice_code="AGO")
        # .update() skips validators on purpose: the rule must stay sound
        # even for numbers the settings form would never accept.
        Organization.objects.filter(pk=org.pk).update(
            stock_alert_mahal=D("-1"), stock_alert_sedang=D("2.5"), stock_alert_cepat_habis=D("0"),
        )
        self._check(org)


class NeedsRestockFilterTests(TestCase):
    """Several shops at once, each with its own numbers (a super_admin view)."""

    def test_each_shop_uses_its_own_numbers(self):
        a = Organization.objects.create(name="Shop A", invoice_code="SA", stock_alert_sedang=D("2"))
        b = Organization.objects.create(name="Shop B", invoice_code="SB", stock_alert_sedang=D("4"))
        Part.objects.create(organization=a, name="Kanvas A", stock_alert_level=L.SEDANG, current_stock=D("3"))
        b_part = Part.objects.create(organization=b, name="Kanvas B", stock_alert_level=L.SEDANG, current_stock=D("3"))
        hits = Part.objects.filter(needs_restock_filter(Organization.objects.filter(pk__in=[a.pk, b.pk])))
        self.assertEqual(list(hits), [b_part])

    def test_no_shops_matches_nothing(self):
        org = Organization.objects.create(name="Shop C", invoice_code="SC")
        Part.objects.create(organization=org, name="Habis", current_stock=D("0"))
        self.assertFalse(Part.objects.filter(needs_restock_filter([])).exists())


class StockAlertAPITestBase(APITestCase):
    """A shop with Made's default numbers and its owner, logged in."""

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor Alerts", invoice_code="AMA")
        self.owner = CustomUser.objects.create_user(
            email="owner.alerts@test.id", password="pass12345!",
            full_name="Made Owner", role=CustomUser.Role.OWNER,
        )
        OrganizationMembership.objects.create(
            organization=self.org, user=self.owner, role="owner", is_active=True,
        )
        self.client.force_authenticate(user=self.owner)

    def part(self, name, level, stock, minimum="0", **extra):
        return Part.objects.create(
            organization=self.org, name=name, stock_alert_level=level,
            current_stock=D(stock), minimum_stock=D(minimum), **extra,
        )

    def made_example(self):
        """Made's own examples, plus parts that should stay quiet."""
        self.part("Alternator", L.MAHAL, "0")
        self.part("Alternator Cadangan", L.MAHAL, "1")       # quiet
        self.part("Kanvas Rem Depan", L.SEDANG, "1", unit="set")
        self.part("Master Rem", L.SEDANG, "3")               # quiet
        self.part("Oli Mesin 10W-40", L.CEPAT_HABIS, "4", unit="liter")
        self.part("Coolant", L.CEPAT_HABIS, "6")             # quiet
        self.part("Busi", L.CUSTOM, "3", minimum="5")
        self.part("Sensor Oksigen", L.NOT_STOCKED, "0")      # quiet

    def low_stock_names(self):
        resp = self.client.get("/api/parts/?low_stock=true")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        return {row["name"] for row in resp.data["results"]}


class LowStockFilterTierTests(StockAlertAPITestBase):

    def test_each_tier_alerts_at_its_own_number(self):
        self.made_example()
        self.assertEqual(
            self.low_stock_names(),
            {"Alternator", "Kanvas Rem Depan", "Oli Mesin 10W-40", "Busi"},
        )

    def test_tidak_distok_never_alerts_even_at_zero(self):
        self.part("Sensor Oksigen", L.NOT_STOCKED, "0")
        self.part("Sensor Negatif", L.NOT_STOCKED, "-2")
        self.assertEqual(self.low_stock_names(), set())

    def test_harian_cadence_no_longer_silences_an_empty_part(self):
        """The rule retired on 12 Dec 2026, proven gone."""
        self.part("Sensor Harian", L.CUSTOM, "0", reorder_cadence=Part.ReorderCadence.HARIAN)
        self.assertEqual(self.low_stock_names(), {"Sensor Harian"})

    def test_changing_the_shops_number_takes_effect(self):
        self.part("Wiper Blade", L.SEDANG, "3")
        self.assertEqual(self.low_stock_names(), set())
        self.org.stock_alert_sedang = D("3")
        self.org.save(update_fields=["stock_alert_sedang"])
        self.assertEqual(self.low_stock_names(), {"Wiper Blade"})

    def test_list_carries_each_parts_alert_threshold(self):
        self.part("Kanvas", L.SEDANG, "9")
        self.part("Busi", L.CUSTOM, "9", minimum="5")
        self.part("Sensor", L.NOT_STOCKED, "9")
        resp = self.client.get("/api/parts/")
        by_name = {row["name"]: row for row in resp.data["results"]}
        self.assertEqual(by_name["Kanvas"]["alert_threshold"], "2.00")
        self.assertEqual(by_name["Busi"]["alert_threshold"], "5.00")
        self.assertIsNone(by_name["Sensor"]["alert_threshold"])
        self.assertEqual(by_name["Kanvas"]["stock_alert_level"], "SEDANG")


class PartStockAlertLevelWriteTests(StockAlertAPITestBase):

    def test_new_part_without_a_level_is_atur_sendiri(self):
        resp = self.client.post("/api/parts/", {"name": "Filter Oli", "unit": "pcs", "unit_price": 45000}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data["part"]["stock_alert_level"], "CUSTOM")
        self.assertEqual(resp.data["part"]["alert_threshold"], "0.00")

    def test_new_part_can_pick_a_tier(self):
        resp = self.client.post(
            "/api/parts/",
            {"name": "Wiper Blade", "unit": "pcs", "unit_price": 60000, "stock_alert_level": "SEDANG"},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Part.objects.get(name="Wiper Blade").stock_alert_level, L.SEDANG)
        self.assertEqual(resp.data["part"]["alert_threshold"], "2.00")

    def test_unknown_level_is_refused(self):
        resp = self.client.post(
            "/api/parts/", {"name": "X", "unit": "pcs", "unit_price": 1, "stock_alert_level": "BOGUS"}, format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("stock_alert_level", resp.data["errors"])

    def test_negative_minimum_stock_is_refused(self):
        resp = self.client.post(
            "/api/parts/", {"name": "X", "unit": "pcs", "unit_price": 1, "minimum_stock": -1}, format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("minimum_stock", resp.data["errors"])

    def test_changing_the_level_is_recorded_in_riwayat_perubahan(self):
        part = self.part("Kanvas Rem", L.CUSTOM, "4", minimum="2")
        resp = self.client.put(f"/api/parts/{part.id}/", {"stock_alert_level": "SEDANG"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["part"]["alert_threshold"], "2.00")
        change = PartFieldChange.objects.get(part=part, field_name="stock_alert_level")
        self.assertEqual(change.field_label, "Tingkat Peringatan Stok")
        self.assertEqual((change.old_value, change.new_value), ("Atur sendiri", "Sedang"))


class RestockAlertsEndpointTests(StockAlertAPITestBase):
    URL = "/api/parts/restock-alerts/"

    def test_most_urgent_first(self):
        self.part("Filter Oli", L.CEPAT_HABIS, "3")
        self.part("Alternator", L.MAHAL, "0")
        self.part("Kanvas Rem Depan", L.SEDANG, "1")
        self.part("Oli Mesin", L.CEPAT_HABIS, "0")
        self.part("Wiper Blade", L.SEDANG, "2")
        self.part("Busi", L.CUSTOM, "1", minimum="2")
        self.part("Coolant", L.CEPAT_HABIS, "8")             # quiet
        resp = self.client.get(self.URL)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [row["name"] for row in resp.data["results"]],
            ["Alternator", "Oli Mesin", "Kanvas Rem Depan", "Wiper Blade", "Filter Oli", "Busi"],
        )
        self.assertEqual(resp.data["count"], 6)
        self.assertEqual(resp.data["out_of_stock_count"], 2)

    def test_echoes_the_shops_numbers(self):
        resp = self.client.get(self.URL)
        self.assertEqual(resp.data["thresholds"], {"mahal": "0.00", "sedang": "2.00", "cepat_habis": "5.00"})
        self.assertEqual(resp.data["count"], 0)

    def test_same_parts_as_the_low_stock_list(self):
        self.made_example()
        resp = self.client.get(self.URL)
        self.assertEqual({row["name"] for row in resp.data["results"]}, self.low_stock_names())

    def test_other_shops_parts_never_show(self):
        other = Organization.objects.create(name="Bengkel Lain", invoice_code="BL")
        Part.objects.create(organization=other, name="Punya Orang", current_stock=D("0"))
        self.assertEqual(self.client.get(self.URL).data["count"], 0)

    def test_user_without_a_shop_gets_404(self):
        loner = CustomUser.objects.create_user(
            email="loner.alerts@test.id", password="pass12345!", full_name="Loner",
        )
        self.client.force_authenticate(user=loner)
        self.assertEqual(self.client.get(self.URL).status_code, status.HTTP_404_NOT_FOUND)

    def test_parts_needing_restock_helper_matches(self):
        self.made_example()
        thresholds, parts = parts_needing_restock(self.org)
        self.assertEqual(thresholds, MADE)
        self.assertEqual(parts[0].name, "Alternator")


class StockSummaryAlertTests(StockAlertAPITestBase):

    def test_counts_split_by_out_and_low_and_match_the_list(self):
        self.made_example()
        result = reports.stock_summary(self.org)
        self.assertEqual(result["out_of_stock_count"], 1)    # Alternator
        self.assertEqual(result["low_stock_count"], 3)       # Kanvas, Oli, Busi
        self.assertEqual(
            result["out_of_stock_count"] + result["low_stock_count"], len(self.low_stock_names()),
        )
        self.assertEqual(result["total_parts"], 8)           # every part, quiet or not

    def test_tidak_distok_counts_in_the_catalog_but_never_as_an_alert(self):
        self.part("Sensor Oksigen", L.NOT_STOCKED, "0")
        result = reports.stock_summary(self.org)
        self.assertEqual((result["total_parts"], result["out_of_stock_count"]), (1, 0))

    def test_alert_level_counts_list_every_tier(self):
        self.made_example()
        counts = reports.stock_summary(self.org)["alert_level_counts"]
        self.assertEqual(counts, {
            "MAHAL": 2, "SEDANG": 2, "CEPAT_HABIS": 2, "CUSTOM": 1, "NOT_STOCKED": 1,
        })

    def test_alert_level_counts_on_an_empty_shop(self):
        counts = reports.stock_summary(self.org)["alert_level_counts"]
        self.assertEqual(set(counts), set(L.values))
        self.assertEqual(sum(counts.values()), 0)

    def test_summary_endpoint_carries_the_counts(self):
        self.made_example()
        resp = self.client.get("/api/parts/stock-summary/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["alert_level_counts"]["SEDANG"], 2)
