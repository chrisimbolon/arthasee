"""
27 Dec 2026 — the part price agreed on the estimate reaches the invoice.
Real path in every test: estimate -> approve -> close -> invoice.
"""
from decimal import Decimal

from apps.estimates.models import Estimate, EstimateLineItem
from apps.inventory.models import Part, PartUsage
from apps.invoicing.models import Invoice, InvoiceLineItem
from apps.invoicing.tests.test_invoicing import InvoicingAPITestBase
from apps.service.models import Vehicle
from apps.workorders.models import WorkOrder, WorkOrderJobLine, WorkOrderMaterialLine
from django.utils import timezone


class AgreedPartPriceTests(InvoicingAPITestBase):

    def setUp(self):
        super().setUp()
        # Its own vehicle: the base fixture's one still has an unbilled job.
        self.car = Vehicle.objects.create(
            organization=self.org, customer=self.customer, plate_number="BP 3311 AS",
            manufacture_year=2020, vehicle_type="Mobil", model="Toyota Fortuner",
        )
        self.brake = Part.objects.create(
            organization=self.org, name="Kampas rem depan", current_stock=Decimal("20"),
            unit_price=Decimal("250000.00"), cost_price=Decimal("185000.00"),
        )
        self.bolt = Part.objects.create(
            organization=self.org, name="Baut", current_stock=Decimal("20"),
            unit_price=Decimal("5000.00"), cost_price=Decimal("2000.00"),
        )

    # ── helpers ──
    def _approved(self, *parts):
        estimate = Estimate.objects.create(organization=self.org, vehicle=self.car)
        for part, quantity, price in parts:
            EstimateLineItem.objects.create(
                organization=self.org, estimate=estimate, kind="part", part=part,
                description=part.name, quantity=Decimal(quantity), unit_price=Decimal(price),
            )
        return estimate.approve(approved_by=self.owner)

    def _add(self, work_order, part, quantity):
        return WorkOrderMaterialLine.objects.create(
            organization=self.org, work_order=work_order, part=part, quantity=Decimal(quantity),
        )

    def _close(self, work_order):
        WorkOrderJobLine.objects.create(
            organization=self.org, work_order=work_order, description="Servis", completed_at=timezone.now(),
        )
        WorkOrder.objects.filter(pk=work_order.pk).update(status="QC", assigned_to=self.mechanic)
        return WorkOrder.objects.get(pk=work_order.pk).close(closed_by=self.owner)

    def _invoice(self, record):
        resp = self.client.post(f"/api/service-records/{record.id}/invoice/", {"labor_lines": []}, format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        return Invoice.objects.get(pk=resp.data["invoice"]["id"])

    def _billed(self, invoice):
        lines = InvoiceLineItem.objects.filter(invoice=invoice, kind="part")
        return sorted((li.part.name, li.quantity, li.unit_price) for li in lines)

    # ── tests ──
    def test_the_agreed_price_reaches_the_invoice(self):
        record = self._close(self._approved((self.brake, "1", "230000"), (self.bolt, "4", "5000")))
        self.assertEqual(self._billed(self._invoice(record)), [
            ("Baut", Decimal("4.00"), Decimal("5000.00")),
            ("Kampas rem depan", Decimal("1.00"), Decimal("230000.00")),
        ])

    def test_a_price_change_after_approval_does_not_change_the_bill(self):
        work_order = self._approved((self.brake, "1", "230000"))
        Part.objects.filter(pk=self.brake.pk).update(unit_price=Decimal("300000"))
        invoice = self._invoice(self._close(work_order))
        self.assertEqual(self._billed(invoice)[0][2], Decimal("230000.00"))

    def test_a_part_agreed_as_free_stays_free(self):
        invoice = self._invoice(self._close(self._approved((self.brake, "1", "0"))))
        self.assertEqual(self._billed(invoice)[0][2], Decimal("0.00"))

    def test_the_cost_side_is_untouched(self):
        work_order = self._approved((self.brake, "1", "230000"))
        line = work_order.material_lines.get()
        self.assertEqual(line.unit_price_at_time, Decimal("185000.00"))
        invoice = self._invoice(self._close(work_order))
        self.assertEqual(invoice.line_items.get(kind="part").unit_cost, Decimal("185000.00"))

    def test_a_part_that_is_not_on_the_estimate_uses_the_normal_price(self):
        work_order = self._approved((self.brake, "1", "230000"))
        self._add(work_order, self.bolt, "2")
        self.assertEqual(self._billed(self._invoice(self._close(work_order)))[0][2], Decimal("5000.00"))

    def test_extra_units_of_an_agreed_part_get_the_agreed_price(self):
        work_order = self._approved((self.brake, "1", "230000"))
        self._add(work_order, self.brake, "2")
        billed = self._billed(self._invoice(self._close(work_order)))
        self.assertEqual([price for _, _, price in billed], [Decimal("230000.00")] * 2)

    def test_extra_units_of_a_free_part_are_not_free(self):
        work_order = self._approved((self.brake, "1", "0"))
        self._add(work_order, self.brake, "1")
        billed = self._billed(self._invoice(self._close(work_order)))
        self.assertEqual([price for _, _, price in billed], [Decimal("0.00"), Decimal("250000.00")])

    def test_the_same_part_at_two_prices_keeps_both(self):
        record = self._close(self._approved((self.brake, "1", "0"), (self.brake, "1", "230000")))
        self.assertEqual(
            [price for _, _, price in self._billed(self._invoice(record))],
            [Decimal("0.00"), Decimal("230000.00")],
        )

    def test_with_two_prices_an_extra_unit_is_not_guessed(self):
        work_order = self._approved((self.brake, "1", "230000"), (self.brake, "2", "240000"))
        self._add(work_order, self.brake, "3")
        billed = {quantity: price for _, quantity, price in self._billed(self._invoice(self._close(work_order)))}
        self.assertEqual(billed[Decimal("3.00")], Decimal("250000.00"))

    def test_a_work_order_approved_before_the_link_existed(self):
        work_order = self._approved((self.brake, "1", "230000"), (self.bolt, "1", "0"))
        work_order.material_lines.update(estimate_line_item=None)
        billed = self._billed(self._invoice(self._close(work_order)))
        self.assertEqual([price for _, _, price in billed], [Decimal("0.00"), Decimal("230000.00")])

    def test_a_work_order_without_an_estimate_uses_the_normal_price(self):
        work_order = WorkOrder.objects.create(organization=self.org, vehicle=self.car)
        self._add(work_order, self.brake, "1")
        record = self._close(work_order)
        self.assertEqual(
            PartUsage.objects.get(service_record=record).unit_price_at_time, Decimal("250000.00"),
        )

    def test_a_part_added_on_the_draft_invoice_gets_the_agreed_price(self):
        invoice = self._invoice(self._close(self._approved((self.brake, "1", "230000"))))
        url = f"/api/invoices/{invoice.id}/"
        self.assertEqual(
            self.client.get(url).data["invoice"]["agreed_part_prices"], {str(self.brake.id): "230000.00"},
        )
        for payload, expected in (({}, "230000.00"), ({"unit_price": 240000}, "240000.00")):
            resp = self.client.post(
                f"{url}part-lines/", {"part": str(self.brake.id), "quantity": 1, **payload}, format="json",
            )
            self.assertEqual(resp.status_code, 201, resp.data)
            newest = InvoiceLineItem.objects.filter(invoice=invoice, kind="part").order_by("-created_at").first()
            self.assertEqual(newest.unit_price, Decimal(expected))

    def test_the_work_order_still_shows_no_price(self):
        work_order = self._approved((self.brake, "1", "230000"))
        line = self.client.get(f"/api/work-orders/{work_order.id}/material-lines/").data["results"][0]
        self.assertFalse([key for key in line if "price" in key or "estimate" in key])
