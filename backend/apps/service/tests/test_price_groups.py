"""
27 Dec 2026 — Golongan Harga. The rules are in apps/service/pricing.py.
Prices follow one job all the way: customer -> estimate -> WO -> invoice.
"""
from decimal import Decimal

from apps.authentication.models import CustomUser
from apps.estimates.models import Estimate, EstimateLineItem
from apps.inventory.models import Part, PartGroupPrice, PartUsage
from apps.invoicing.models import Invoice, InvoiceLineItem
from apps.invoicing.suggestions import suggested_labor_lines
from apps.invoicing.tests.test_invoicing import InvoicingAPITestBase
from apps.organizations.models import Organization, OrganizationMembership
from apps.workorders.models import WorkOrder, WorkOrderJobLine, WorkOrderMaterialLine
from django.utils import timezone

from ..models import Customer, PriceGroup, ServiceItem, Vehicle
from ..pricing import labor_price

URL = "/api/price-groups/"


class PriceGroupBase(InvoicingAPITestBase):

    def setUp(self):
        super().setUp()
        self.staff = CustomUser.objects.create_user(
            email="staff.golongan@test.id", password="pass12345!", full_name="SA Staff",
        )
        OrganizationMembership.objects.create(organization=self.org, user=self.staff, role="member", is_active=True)
        self.friend = PriceGroup.objects.create(
            organization=self.org, name="Teman", customer_type="INDIVIDUAL", labor_percent=-10,
        )
        self.police = PriceGroup.objects.create(
            organization=self.org, name="Polisi", customer_type="INSTITUTIONAL",
        )
        self.budi = Customer.objects.create(organization=self.org, name="Budi", price_group=self.friend)
        self.car = Vehicle.objects.create(
            organization=self.org, customer=self.budi, plate_number="BP 3311 AS",
            manufacture_year=2020, vehicle_type="Mobil", model="Toyota Fortuner", body_style="SUV",
        )
        self.brake = Part.objects.create(
            organization=self.org, name="Kampas rem", current_stock=Decimal("20"),
            unit_price=Decimal("250000.00"), cost_price=Decimal("185000.00"),
        )
        PartGroupPrice.objects.create(
            organization=self.org, part=self.brake, price_group=self.friend, price=Decimal("230000.00"),
        )
        self.bolt = Part.objects.create(
            organization=self.org, name="Baut", current_stock=Decimal("20"),
            unit_price=Decimal("5000.00"), cost_price=Decimal("2000.00"),
        )
        self.tune_up = ServiceItem.record(
            organization=self.org, name="Tune-up", default_price="300000",
            class_prices={"SUV": "175000"}, created_by=self.owner,
        )

    def _estimate(self):
        # Read again: self.car still holds the customer as setUp made it.
        return Estimate.objects.create(organization=self.org, vehicle=Vehicle.objects.get(pk=self.car.pk))

    def _line(self, estimate, price, *, part=None, service_item=None, **extra):
        return self.client.post(f"/api/estimates/{estimate.pk}/line-items/", {
            "kind": "part" if part else "labor",
            "description": part.name if part else (service_item.name if service_item else "Jasa lain"),
            "quantity": 1, "unit_price": price,
            "part": str(part.pk) if part else None,
            "service_item": str(service_item.pk) if service_item else None, **extra,
        }, format="json")

    def _get(self, estimate):
        return self.client.get(f"/api/estimates/{estimate.pk}/").data["estimate"]

    def _close(self, work_order):
        WorkOrderJobLine.objects.create(
            organization=self.org, work_order=work_order, description="Servis", completed_at=timezone.now(),
        )
        WorkOrder.objects.filter(pk=work_order.pk).update(status="QC", assigned_to=self.mechanic)
        return WorkOrder.objects.get(pk=work_order.pk).close(closed_by=self.owner)

    def _move_budi_to(self, group):
        Customer.objects.filter(pk=self.budi.pk).update(price_group=group)


class LaborPriceTests(PriceGroupBase):

    def test_percent_and_rounding_to_a_thousand(self):
        for percent, price, expected in (
            (-10, "175000", "158000"),   # 157.500 -> up
            (-10, "300000", "270000"),
            (5, "175000", "184000"),     # 183.750
            (0, "175500", "175500"),     # 0% never rounds
            (-90, "1000", "100"),        # would round to nothing
        ):
            self.friend.labor_percent = percent
            self.assertEqual(labor_price(Decimal(price), self.friend), Decimal(expected), (percent, price))

    def test_reguler_is_untouched(self):
        self.assertEqual(labor_price(Decimal("175500"), None), Decimal("175500"))


class SettingsTests(PriceGroupBase):

    def _rows(self):
        return [
            {k: g[k] for k in ("id", "name", "customer_type", "labor_percent", "is_active")}
            for g in self.client.get(URL).data["groups"]
        ]

    def _save(self, rows, show=True):
        return self.client.put(URL, {"show_on_estimate": show, "groups": rows}, format="json")

    def test_list_shows_what_is_in_use(self):
        data = self.client.get(URL).data
        by_name = {g["name"]: g for g in data["groups"]}
        self.assertEqual((by_name["Teman"]["customer_count"], by_name["Teman"]["in_use"]), (1, True))
        self.assertEqual((by_name["Polisi"]["customer_count"], by_name["Polisi"]["in_use"]), (0, False))
        self.assertEqual((data["can_edit"], data["show_on_estimate"]), (True, True))

    def test_add_change_and_delete_in_one_save(self):
        rows = [r for r in self._rows() if r["name"] != "Polisi"]
        rows[0]["labor_percent"] = -15
        rows.append({"name": "Perusahaan", "customer_type": "INSTITUTIONAL", "labor_percent": 5})
        resp = self._save(rows, show=False)
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual({g["name"]: g["labor_percent"] for g in resp.data["groups"]}, {"Teman": -15, "Perusahaan": 5})
        self.org.refresh_from_db()
        self.assertFalse(self.org.show_price_group)

    def test_two_groups_can_swap_names(self):
        rows = self._rows()
        rows[0]["name"], rows[1]["name"] = rows[1]["name"], rows[0]["name"]
        self.assertEqual(self._save(rows).status_code, 200)
        self.friend.refresh_from_db()
        self.assertEqual(self.friend.name, "Polisi")

    def test_refused_saves_change_nothing(self):
        good = self._rows()
        bad = {
            "in use": [r for r in good if r["name"] != "Teman"],
            "twice": good + [{"name": "teman", "customer_type": "INDIVIDUAL"}],
            "reguler": good + [{"name": " reguler ", "customer_type": "INDIVIDUAL"}],
            "no name": good + [{"name": " ", "customer_type": "INDIVIDUAL"}],
            "type": good + [{"name": "Baru", "customer_type": "X"}],
            "percent": good + [{"name": "Baru", "customer_type": "INDIVIDUAL", "labor_percent": -95}],
            "decimals": good + [{"name": "Baru", "customer_type": "INDIVIDUAL", "labor_percent": "2.5"}],
            "type in use": [{**r, "customer_type": "INSTITUTIONAL"} for r in good],
            "not a list": None,
        }
        for why, rows in bad.items():
            self.assertEqual(self._save(rows, show=False).status_code, 400, why)
        self.assertEqual(self._rows(), good)
        self.org.refresh_from_db()
        self.assertTrue(self.org.show_price_group)

    def test_staff_can_read_but_not_change(self):
        self.client.force_authenticate(user=self.staff)
        self.assertFalse(self.client.get(URL).data["can_edit"])
        self.assertEqual(self._save(self._rows()).status_code, 403)

    def test_another_shop_is_not_visible_or_changeable(self):
        other = Organization.objects.create(name="Bengkel Lain", invoice_code="BL")
        theirs = PriceGroup.objects.create(organization=other, name="Rahasia", customer_type="INDIVIDUAL")
        self.assertNotIn("Rahasia", [r["name"] for r in self._rows()])
        rows = self._rows() + [{"id": str(theirs.pk), "name": "Diambil", "customer_type": "INDIVIDUAL"}]
        self.assertEqual(self._save(rows).status_code, 400)


class CustomerGroupTests(PriceGroupBase):

    def _put(self, **data):
        return self.client.put(f"/api/customers/{self.budi.pk}/", data, format="json")

    def _group(self):
        self.budi.refresh_from_db()
        return self.budi.price_group

    def test_the_owner_changes_it_and_it_is_in_the_history(self):
        self.assertEqual(self._put(price_group=None).status_code, 200)
        self.assertIsNone(self._group())
        change = self.budi.field_changes.get()
        self.assertEqual((change.field_label, change.old_value, change.new_value), ("Golongan Harga", "Teman", "Reguler"))

    def test_staff_cannot_change_it_but_can_edit_the_rest(self):
        self.client.force_authenticate(user=self.staff)
        self.assertEqual(self._put(price_group=None).status_code, 400)
        resp = self._put(phone="0812", price_group=str(self.friend.pk))
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(self._group(), self.friend)

    def test_the_group_must_fit_the_customer_type(self):
        self.assertEqual(self._put(price_group=str(self.police.pk)).status_code, 400)
        resp = self._put(price_group=str(self.police.pk), customer_type="INSTITUTIONAL")
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(self._group(), self.police)

    def test_changing_the_type_goes_back_to_reguler(self):
        self.client.force_authenticate(user=self.staff)      # also when staff correct the type
        for sent in ({}, {"price_group": None}, {"price_group": str(self.friend.pk)}):
            Customer.objects.filter(pk=self.budi.pk).update(customer_type="INDIVIDUAL", price_group=self.friend)
            resp = self._put(customer_type="INSTITUTIONAL", **sent)
            self.assertEqual(resp.status_code, 200, resp.data)
            self.assertIsNone(self._group())

    def test_an_inactive_or_foreign_group_is_refused(self):
        self._move_budi_to(None)
        PriceGroup.objects.filter(pk=self.friend.pk).update(is_active=False)
        self.assertEqual(self._put(price_group=str(self.friend.pk)).status_code, 400)
        other = Organization.objects.create(name="Bengkel Lain", invoice_code="BL")
        theirs = PriceGroup.objects.create(organization=other, name="Teman", customer_type="INDIVIDUAL")
        self.assertEqual(self._put(price_group=str(theirs.pk)).status_code, 400)

    def test_tambah_pelanggan(self):
        body = {"customer": {"name": "Rina", "price_group": str(self.friend.pk)}, "vehicle": None}
        resp = self.client.post("/api/customers/with-vehicle/", body, format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["customer"]["price_group_name"], "Teman")

        self.client.force_authenticate(user=self.staff)
        resp = self.client.post("/api/customers/with-vehicle/", body, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("price_group", resp.data["errors"]["customer"])
        resp = self.client.post(
            "/api/customers/with-vehicle/", {"customer": {"name": "Sari"}, "vehicle": None}, format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertIsNone(resp.data["customer"]["price_group"])


class PartGroupPriceTests(PriceGroupBase):

    def _put(self, prices, part=None):
        return self.client.put(
            f"/api/parts/{(part or self.brake).pk}/group-prices/", {"prices": prices}, format="json",
        )

    def test_set_change_and_clear(self):
        resp = self._put({str(self.friend.pk): 225000, str(self.police.pk): 275000})
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data["part"]["group_prices"], {
            str(self.friend.pk): "225000.00", str(self.police.pk): "275000.00",
        })
        self.assertEqual(self._put({str(self.friend.pk): None}).status_code, 200)
        self.assertEqual(list(self.brake.group_prices.values_list("price_group__name", flat=True)), ["Polisi"])
        self.assertEqual(
            set(self.brake.field_changes.values_list("field_label", "old_value", "new_value")),
            {("Harga Teman", "Rp 230.000", "Rp 225.000"), ("Harga Polisi", "(ikut Reguler)", "Rp 275.000"),
             ("Harga Teman", "Rp 225.000", "(ikut Reguler)")},
        )

    def test_bad_prices_save_nothing(self):
        for bad in (0, -1, "abc", "NaN", "99999999999"):
            resp = self._put({str(self.police.pk): 275000, str(self.friend.pk): bad})
            self.assertEqual(resp.status_code, 400, bad)
        self.assertEqual(self.brake.group_prices.get().price, Decimal("230000.00"))
        self.assertEqual(self._put(None).status_code, 400)

    def test_only_the_owner(self):
        self.client.force_authenticate(user=self.staff)
        self.assertEqual(self._put({str(self.friend.pk): 1000}).status_code, 403)

    def test_the_part_list_carries_them(self):
        parts = {p["name"]: p for p in self.client.get("/api/parts/").data["results"]}
        self.assertEqual(parts["Kampas rem"]["group_prices"], {str(self.friend.pk): "230000.00"})
        self.assertEqual(parts["Baut"]["group_prices"], {})


class EstimatePriceTests(PriceGroupBase):

    def test_the_estimate_takes_the_customers_group(self):
        data = self._get(self._estimate())
        self.assertEqual((data["price_group"], data["price_group_name"]), (self.friend.pk, "Teman"))
        self.assertIsNone(data["price_change"])

    def test_the_name_can_be_switched_off(self):
        Organization.objects.filter(pk=self.org.pk).update(show_price_group=False)
        estimate = self._estimate()
        self.assertIsNone(self._get(estimate)["price_group_name"])
        self._move_budi_to(None)
        change = self._get(estimate)["price_change"]
        self.assertEqual((change["from"], change["to"]), (None, None))

    def test_the_jasa_list_is_priced_for_the_group(self):
        url = f"/api/service-items/?vehicle={self.car.pk}"

        def price(query):
            return self.client.get(url + query).data["results"][0]["price_for_vehicle"]

        self.assertEqual(price(""), "175000.00")
        self.assertEqual(price(f"&price_group={self.friend.pk}"), "158000.00")
        self.assertEqual(self.client.get(url + "&price_group=x").status_code, 404)

    def test_a_line_remembers_both_prices(self):
        estimate = self._estimate()
        self.assertEqual(self._line(estimate, 230000, part=self.brake).status_code, 201)
        self.assertEqual(self._line(estimate, 158000, service_item=self.tune_up).status_code, 201)
        self.assertEqual(self._line(estimate, 5000, part=self.bolt).status_code, 201)
        self.assertEqual(self._line(estimate, 99000).status_code, 201)
        lines = {li["description"]: (li["list_price"], li["regular_price"]) for li in self._get(estimate)["line_items"]}
        self.assertEqual(lines, {
            "Kampas rem": ("230000.00", "250000.00"), "Tune-up": ("158000.00", "175000.00"),
            "Baut": ("5000.00", "5000.00"), "Jasa lain": (None, None),
        })

    def test_only_the_owner_goes_below_the_customers_price(self):
        estimate = self._estimate()
        self.client.force_authenticate(user=self.staff)
        resp = self._line(estimate, 229000, part=self.brake)
        self.assertEqual(resp.status_code, 403)
        self.assertIn("230.000", resp.data["message"])
        self.assertEqual(self._line(estimate, 100000, service_item=self.tune_up).status_code, 403)
        self.assertEqual(self._line(estimate, 230000, part=self.brake).status_code, 201)
        self.assertEqual(self._line(estimate, 260000, part=self.brake).status_code, 201)
        self.assertEqual(self._line(estimate, 10000).status_code, 201)   # typed jasa: no list price
        self.client.force_authenticate(user=self.owner)
        self.assertEqual(self._line(estimate, 200000, part=self.brake).status_code, 201)

    def test_the_client_cannot_send_the_list_price(self):
        estimate = self._estimate()
        self._line(estimate, 230000, part=self.brake, list_price=1, regular_price=1)
        self.assertEqual(estimate.line_items.get().list_price, Decimal("230000.00"))

    def test_only_the_owner_sees_the_profit(self):
        estimate = self._estimate()
        self._line(estimate, 230000, part=self.brake)
        self._line(estimate, 158000, service_item=self.tune_up)
        Part.objects.filter(pk=self.bolt.pk).update(cost_price=0)
        self._line(estimate, 5000, part=self.bolt)
        self.assertEqual(self._get(estimate)["parts_profit"], {"amount": "45000.00", "without_cost": 1})
        self.client.force_authenticate(user=self.staff)
        self.assertIsNone(self._get(estimate)["parts_profit"])


class RefreshPricesTests(PriceGroupBase):

    def setUp(self):
        super().setUp()
        self._move_budi_to(None)
        self.estimate = self._estimate()
        self._line(self.estimate, 250000, part=self.brake)
        self._line(self.estimate, 175000, service_item=self.tune_up)
        self._line(self.estimate, 4000, part=self.bolt)      # typed by the owner
        self._line(self.estimate, 99000)                     # typed jasa
        self._move_budi_to(self.friend)
        self.url = f"/api/estimates/{self.estimate.pk}/refresh-prices/"

    def test_the_page_says_so_and_the_total_it_promises_is_the_total_you_get(self):
        before = self._get(self.estimate)
        self.assertEqual(before["price_change"], {"from": "Reguler", "to": "Teman", "total": "491000.00"})
        self.client.force_authenticate(user=self.staff)      # the owner already chose the group
        resp = self.client.post(self.url)
        self.assertEqual(resp.status_code, 200, resp.data)
        after = resp.data["estimate"]
        self.assertEqual(Decimal(after["total"]), Decimal("491000.00"))
        self.assertEqual((after["price_group_name"], after["price_change"]), ("Teman", None))
        self.assertEqual(
            {li["description"]: li["unit_price"] for li in after["line_items"]},
            {"Kampas rem": "230000.00", "Tune-up": "158000.00", "Baut": "4000.00", "Jasa lain": "99000.00"},
        )

    def test_nothing_changes_by_itself(self):
        self._line(self.estimate, 250000, part=self.brake)
        self.assertEqual(
            set(self.estimate.line_items.filter(part=self.brake).values_list("unit_price", "list_price")),
            {(Decimal("250000.00"), Decimal("250000.00"))},
        )

    def test_lines_from_before_golongan_harga(self):
        self.estimate.line_items.update(list_price=None, regular_price=None)
        self.assertEqual(self.client.post(self.url).status_code, 200)
        self.assertEqual(self.estimate.line_items.get(part=self.brake).unit_price, Decimal("230000.00"))
        self.assertEqual(self.estimate.line_items.get(part=self.bolt).unit_price, Decimal("4000.00"))

    def test_a_group_that_is_switched_off_counts_as_reguler(self):
        PriceGroup.objects.filter(pk=self.friend.pk).update(is_active=False)
        self.assertIsNone(self._get(self.estimate)["price_change"])
        self.assertIsNone(self._estimate().price_group)
        self.assertEqual(Customer.objects.get(pk=self.budi.pk).price_group, self.friend)   # kept for later

    def test_a_decided_estimate_never_changes(self):
        Estimate.objects.get(pk=self.estimate.pk).approve(approved_by=self.owner)
        self.assertIsNone(self._get(self.estimate)["price_change"])
        self.assertEqual(self.client.post(self.url).status_code, 409)
        self.assertEqual(self.estimate.line_items.get(part=self.brake).unit_price, Decimal("250000.00"))


class WholeJobTests(PriceGroupBase):

    def test_what_is_added_later_uses_the_group_of_the_estimate(self):
        estimate = self._estimate()
        EstimateLineItem.objects.create(
            organization=self.org, estimate=estimate, kind="part", part=self.bolt,
            description="Baut", quantity=1, unit_price=Decimal("5000"),
        )
        work_order = estimate.approve(approved_by=self.owner)
        self._move_budi_to(None)                             # changed too late for this job
        WorkOrderMaterialLine.objects.create(
            organization=self.org, work_order=work_order, part=self.brake, quantity=1,
        )
        WorkOrderJobLine.objects.create(
            organization=self.org, work_order=work_order, description="Tune-up",
            service_item=self.tune_up, completed_at=timezone.now(),
        )
        record = self._close(work_order)
        self.assertEqual(
            PartUsage.objects.get(service_record=record, part=self.brake).unit_price_at_time, Decimal("230000.00"),
        )
        suggested = {line["description"]: line["unit_price"] for line in suggested_labor_lines(record)}
        self.assertEqual(suggested["Tune-up"], Decimal("158000.00"))

        resp = self.client.post(f"/api/service-records/{record.pk}/invoice/", {}, format="json")
        invoice = Invoice.objects.get(pk=resp.data["invoice"]["id"])
        shown = self.client.get(f"/api/invoices/{invoice.pk}/").data["invoice"]
        self.assertEqual(shown["price_group"], str(self.friend.pk))
        resp = self.client.post(
            f"/api/invoices/{invoice.pk}/part-lines/", {"part": str(self.brake.pk), "quantity": 1}, format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(
            set(InvoiceLineItem.objects.filter(invoice=invoice, part=self.brake).values_list("unit_price", flat=True)),
            {Decimal("230000.00")},
        )

    def test_a_job_without_an_estimate_uses_the_customers_group(self):
        work_order = WorkOrder.objects.create(organization=self.org, vehicle=self.car)
        WorkOrderMaterialLine.objects.create(
            organization=self.org, work_order=work_order, part=self.brake, quantity=1,
        )
        record = self._close(work_order)
        self.assertEqual(PartUsage.objects.get(service_record=record).unit_price_at_time, Decimal("230000.00"))

    def test_the_cost_is_never_touched(self):
        work_order = WorkOrder.objects.create(organization=self.org, vehicle=self.car)
        line = WorkOrderMaterialLine.objects.create(
            organization=self.org, work_order=work_order, part=self.brake, quantity=1,
        )
        self.assertEqual(line.unit_price_at_time, Decimal("185000.00"))
