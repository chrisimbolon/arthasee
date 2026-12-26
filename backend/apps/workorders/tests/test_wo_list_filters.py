"""
26 Dec 2026 — the Work Order list's filters: mechanic, date, payment status,
brand/model, alone and combined.
"""
import uuid
from datetime import date, datetime

from apps.authentication.models import CustomUser
from apps.invoicing.models import Invoice
from apps.organizations.models import Organization, OrganizationMembership
from apps.service.models import Customer, ServiceRecord, Vehicle
from django.utils import timezone
from rest_framework.test import APITestCase

from ..models import Mechanic, WorkOrder

URL = "/api/work-orders/"


class WorkOrderListFilterTests(APITestCase):

    def setUp(self):
        self.org = Organization.objects.create(name="Arya Motor", invoice_code="AM")
        self.customer = Customer.objects.create(organization=self.org, name="Brian Sira")
        self.mechanic = Mechanic.objects.create(organization=self.org, name="Budi")
        member = CustomUser.objects.create_user(
            email="member.wofilters@test.id", password="pass12345!", full_name="Staff Member",
        )
        OrganizationMembership.objects.create(organization=self.org, user=member, role="member", is_active=True)
        self.client.force_authenticate(user=member)

    def _work_order(self, plate, *, status="OPEN", **vehicle):
        """A "Honda Brio" typed as free text, unless `vehicle` says otherwise."""
        fields = {"model": "Honda Brio", **vehicle}
        car = Vehicle.objects.create(
            organization=self.org, customer=self.customer, plate_number=plate,
            manufacture_year=2022, vehicle_type="Mobil", **fields,
        )
        return WorkOrder.objects.create(organization=self.org, vehicle=car, assigned_to=self.mechanic, status=status)

    def _invoiced(self, plate, invoice_status):
        wo = self._work_order(plate, status="DONE")
        wo.service_record = ServiceRecord.objects.create(
            organization=self.org, vehicle=wo.vehicle, service_date=date.today(),
            odometer_km=15000, issue_description="Servis rutin",
        )
        wo.save(update_fields=["service_record"])
        invoice = Invoice.objects.create(service_record=wo.service_record)
        Invoice.objects.filter(pk=invoice.pk).update(status=invoice_status)

    def _plates(self, **params):
        resp = self.client.get(URL, params)
        self.assertEqual(resp.status_code, 200, resp.data)
        return {row["vehicle_plate"] for row in resp.data["results"]}

    # ── mechanic ──
    def test_mechanic(self):
        other = Mechanic.objects.create(organization=self.org, name="Alex")
        self._work_order("BP 1 A")
        WorkOrder.objects.filter(pk=self._work_order("BP 2 A").pk).update(assigned_to=other)
        WorkOrder.objects.filter(pk=self._work_order("BP 3 A").pk).update(assigned_to=None)
        self.assertEqual(self._plates(mechanic=str(other.pk)), {"BP 2 A"})
        self.assertEqual(self._plates(mechanic="none"), {"BP 3 A"})

    # ── date ──
    def test_dates_include_both_ends_and_use_the_shops_day(self):
        """01:30 on 2 Dec in the shop is still 1 Dec in UTC."""
        days = {
            "BP 1 A": datetime(2026, 11, 30, 23, 59),
            "BP 2 A": datetime(2026, 12, 2, 1, 30),
            "BP 3 A": datetime(2026, 12, 5, 23, 30),
        }
        for plate, when in days.items():
            WorkOrder.objects.filter(pk=self._work_order(plate).pk).update(created_at=timezone.make_aware(when))
        self.assertEqual(self._plates(date_from="2026-12-02", date_to="2026-12-05"), {"BP 2 A", "BP 3 A"})
        self.assertEqual(self._plates(date_from="2026-12-03"), {"BP 3 A"})
        self.assertEqual(self._plates(date_to="2026-12-01"), {"BP 1 A"})

    # ── payment ──
    def test_payment_matches_what_the_pill_shows(self):
        self._work_order("BP NONE")
        for value in ("DRAFT", "ISSUED", "PARTIALLY_PAID", "PAID", "CANCELLED"):
            self._invoiced(f"BP {value}", value)
        for value, plates in {
            "UNBILLED": {"BP NONE", "BP DRAFT"},
            "UNPAID": {"BP ISSUED", "BP PARTIALLY_PAID"},
            "ISSUED": {"BP ISSUED"},
            "PARTIALLY_PAID": {"BP PARTIALLY_PAID"},
            "PAID": {"BP PAID"},
            "CANCELLED": {"BP CANCELLED"},
        }.items():
            self.assertEqual(self._plates(payment=value), plates, value)

    # ── vehicle ──
    def test_brand_and_model_also_find_vehicles_saved_as_free_text(self):
        self._work_order("BP 1 A", brand="TOYOTA", model_name="Avanza")
        self._work_order("BP 2 A", brand="TOYOTA", model_name="Rush")
        self._work_order("BP 3 A", model="toyota avanza 1.3")  # before Merek/Model existed
        self._work_order("BP 4 A")  # "Honda Brio" as text
        self.assertEqual(self._plates(brand="TOYOTA"), {"BP 1 A", "BP 2 A", "BP 3 A"})
        self.assertEqual(self._plates(brand="TOYOTA", model="Avanza"), {"BP 1 A", "BP 3 A"})
        self.assertEqual(self._plates(brand="HONDA"), {"BP 4 A"})

    # ── together ──
    def test_filters_combine_with_the_tab_and_the_search(self):
        self._work_order("BP 1 ZZ", status="QC")
        self._work_order("BP 2 ZZ", status="DONE")
        self._work_order("BP 3 AA", status="QC")
        today = timezone.localtime().date().isoformat()
        self.assertEqual(self._plates(
            status="ACTIVE", search="ZZ", mechanic=str(self.mechanic.pk), payment="UNBILLED",
            date_from=today, date_to=today, brand="HONDA", model="Brio",
        ), {"BP 1 ZZ"})

    def test_a_value_that_makes_no_sense_is_an_error_not_the_whole_list(self):
        self._work_order("BP 1 A")
        for params in ({"mechanic": "budi"}, {"payment": "LUNAS"}, {"date_from": "26/12/2026"}):
            resp = self.client.get(URL, params)
            self.assertEqual(resp.status_code, 400, params)
            self.assertIn("tidak valid", resp.data["message"])

    # ── the dropdowns ──
    def test_options_list_only_what_is_on_this_shops_work_orders(self):
        Mechanic.objects.create(organization=self.org, name="Belum Pernah")
        self._work_order("BP 1 A", brand="TOYOTA", model_name="Rush")
        self._work_order("BP 2 A", brand="TOYOTA", model_name="Avanza")
        self._work_order("BP 3 A", model="toyota avanza")
        self._work_order("BP 4 A")

        other = Organization.objects.create(name="Bengkel Lain", invoice_code="BL")
        customer = Customer.objects.create(organization=other, name="Orang Lain")
        vehicle = Vehicle.objects.create(
            organization=other, customer=customer, plate_number="BP 9 Z", manufacture_year=2020,
            vehicle_type="Mobil", brand="KIA", model_name="Picanto",
        )
        WorkOrder.objects.create(
            organization=other, vehicle=vehicle,
            assigned_to=Mechanic.objects.create(organization=other, name="Mekanik Lain"),
        )

        data = self.client.get(f"{URL}filter-options/").data
        self.assertEqual([m["name"] for m in data["mechanics"]], ["Budi"])
        self.assertEqual(data["brands"], [
            {"code": "HONDA", "label": "Honda", "models": ["Brio"]},
            {"code": "TOYOTA", "label": "Toyota", "models": ["Avanza", "Rush"]},
        ])

    def test_an_unknown_mechanic_finds_nothing(self):
        self._work_order("BP 1 A")
        self.assertEqual(self._plates(mechanic=str(uuid.uuid4())), set())

    def test_no_filter_shows_everything(self):
        self._work_order("BP 1 A")
        self._work_order("BP 2 A", status="DONE")
        self.assertEqual(self._plates(), {"BP 1 A", "BP 2 A"})
        self.assertEqual(self._plates(mechanic="", payment="", brand=""), {"BP 1 A", "BP 2 A"})
