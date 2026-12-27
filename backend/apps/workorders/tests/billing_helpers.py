"""Shared by tests that need a previous job to be billed (27 Dec 2026)."""
from decimal import Decimal

from apps.invoicing.models import Invoice, InvoiceLineItem


def bill(record, *, status="ISSUED", amount="300000.00", due_date=None):
    """An invoice with one jasa line, put straight into `status`."""
    invoice = Invoice.objects.create(service_record=record, due_date=due_date)
    InvoiceLineItem.objects.create(
        organization=invoice.organization, invoice=invoice, kind="labor", description="Jasa",
        quantity=Decimal("1"), unit_price=Decimal(amount),
    )
    Invoice.objects.filter(pk=invoice.pk).update(status=status)
    return Invoice.objects.get(pk=invoice.pk)


def settle(record):
    """The job is billed and paid, so the vehicle may start a new one."""
    return bill(record, status="PAID")
