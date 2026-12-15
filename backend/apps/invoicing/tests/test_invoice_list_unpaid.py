# =============================================================================
# === backend/apps/invoicing/tests/test_invoice_list_unpaid.py ===
# =============================================================================
"""
15 Dec 2026 — Phase 4 ("uang di HP"): GET /api/invoices/?status=UNPAID —
every invoice a payment can still be recorded against (Diterbitkan +
Dibayar Sebagian). Used by "Catat Bayar" on the phone. Everything else
about the list is unchanged (test_invoicing.py, InvoiceListTests).
"""
from rest_framework import status

from .test_invoicing import InvoiceListTests, InvoicingAPITestBase

URL = "/api/invoices/"


class InvoiceListUnpaidTests(InvoicingAPITestBase):
    # The helper only — not InvoiceListTests' own tests, which run there.
    _create_invoice = InvoiceListTests._create_invoice

    def _issue(self, invoice_id):
        resp = self.client.patch(f"/api/invoices/{invoice_id}/status/", {"status": "ISSUED"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)

    def _pay(self, invoice_id, amount):
        resp = self.client.post(f"/api/invoices/{invoice_id}/payments/", {"amount": amount, "method": "cash"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)

    def _pay_in_full(self, invoice_id):
        # The real balance — whatever tax rules the shop has, it pays the lot.
        balance = self.client.get(f"/api/invoices/{invoice_id}/").data["invoice"]["balance_due"]
        self._pay(invoice_id, balance)

    def ids(self, **params):
        resp = self.client.get(URL, params)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        return {inv["id"] for inv in resp.data["invoices"]}

    def test_unpaid_is_issued_plus_partially_paid(self):
        draft = self._create_invoice("BP 8101 AA")
        issued = self._create_invoice("BP 8102 AA")
        self._issue(issued)
        partial = self._create_invoice("BP 8103 AA", labor_total=200000)
        self._issue(partial)
        self._pay(partial, 50000)
        paid = self._create_invoice("BP 8104 AA", labor_total=100000)
        self._issue(paid)
        self._pay_in_full(paid)

        self.assertEqual(self.ids(status="UNPAID"), {issued, partial})
        self.assertNotIn(draft, self.ids(status="UNPAID"))
        self.assertNotIn(paid, self.ids(status="UNPAID"))

    def test_unpaid_combines_with_search(self):
        a = self._create_invoice("BP 8201 AA")
        self._issue(a)
        b = self._create_invoice("BP 8202 ZZ")
        self._issue(b)
        self.assertEqual(self.ids(status="UNPAID", search="ZZ"), {b})

    def test_unpaid_rows_carry_the_balance_due(self):
        inv = self._create_invoice("BP 8301 AA", labor_total=300000)
        self._issue(inv)
        self._pay(inv, 100000)
        row = next(r for r in self.client.get(URL, {"status": "UNPAID"}).data["invoices"] if r["id"] == inv)
        self.assertEqual(row["status"], "PARTIALLY_PAID")
        self.assertLess(float(row["balance_due"]), float(row["total"]))
        self.assertGreater(float(row["balance_due"]), 0)

    def test_plain_status_filters_unchanged(self):
        issued = self._create_invoice("BP 8401 AA")
        self._issue(issued)
        self._create_invoice("BP 8402 AA")
        self.assertEqual(self.ids(status="ISSUED"), {issued})
