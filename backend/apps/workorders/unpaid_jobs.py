"""
27 Dec 2026 — a vehicle with an unfinished bill gets no new job (Pak Made).

One rule, asked at every door that starts a job: a new estimate, approving an
estimate, a direct Work Order, and a booking that becomes a Work Order.

  UNBILLED  WO finished, no invoice made        blocks; the shop makes it
  DRAFT     invoice made, never issued          blocks; the shop issues it
  UNPAID    issued, money still owed, no due    blocks; the OWNER may allow it,
            date or past it                     with a reason (kept for good)
  NOT_DUE   issued, due date not reached        a warning only: agreed credit

A vehicle under an active contract is exempt: a contract pays per termin, not
per visit. A cancelled or fully paid invoice, or one of Rp 0 (a free warranty
job), owes nothing. The customer's OTHER cars never block, they are shown.

What the owner allows is exactly the invoices he saw (UnpaidJobOverride): the
estimate made with it can be approved without asking twice, but a debt that
appears later asks again.
"""
from decimal import Decimal

from apps.accounting.periods import safe_local_date
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response

from .models import UnpaidJobOverride, WorkOrder

ZERO = Decimal("0")
MUST_BILL = ("UNBILLED", "DRAFT")
UNDER_CONTRACT = {"contract_vehicles__contract__status": "ACTIVE"}


class UnpaidJobs(Exception):
    """Carries the report; the view turns it into a 409 with response()."""

    def __init__(self, report):
        self.report = report
        super().__init__(report["message"])

    def response(self):
        return Response(
            {"success": False, "code": "UNPAID_JOBS", "message": self.report["message"], "unpaid": self.report},
            status=status.HTTP_409_CONFLICT,
        )


def _rupiah(amount):
    return "Rp " + f"{amount:,.0f}".replace(",", ".")


def _items(vehicles):
    """Every open bill on these vehicles (a queryset), oldest service first."""
    from apps.invoicing.models import Invoice

    today = timezone.localdate()
    items = []

    finished = (
        WorkOrder.objects.filter(vehicle__in=vehicles, status="DONE", service_record__isnull=False)
        .filter(service_record__invoice__isnull=True)
        .select_related("vehicle", "service_record")
    )
    for order in finished:
        items.append(_item("UNBILLED", order.vehicle, order.service_record, order.number))

    invoices = (
        Invoice.objects.filter(
            service_record__vehicle__in=vehicles, status__in=("DRAFT", "ISSUED", "PARTIALLY_PAID"),
        )
        .select_related("service_record__vehicle", "service_record__work_order")
        .prefetch_related("line_items", "payments")
    )
    for invoice in invoices:
        record = invoice.service_record
        order = getattr(record, "work_order", None)
        if invoice.status == "DRAFT":
            kind = "DRAFT"
        elif invoice.balance_due <= ZERO:
            continue
        elif invoice.due_date is not None and invoice.due_date >= today:
            kind = "NOT_DUE"
        else:
            kind = "UNPAID"
        items.append(_item(kind, record.vehicle, record, order.number if order else None, invoice))

    return sorted(items, key=lambda item: item["service_date"])


def _item(kind, vehicle, record, wo_number, invoice=None):
    return {
        "kind": kind,
        "vehicle_id": str(vehicle.id),
        "vehicle_plate": vehicle.plate_number,
        "work_order_number": wo_number,
        "service_record_id": str(record.id),
        "service_date": record.service_date.isoformat(),
        "invoice_id": str(invoice.id) if invoice else None,
        "invoice_number": invoice.number if invoice else None,
        "due_date": invoice.due_date.isoformat() if invoice and invoice.due_date else None,
        # A draft can still change, so it has no amount owed yet.
        "amount": f"{invoice.balance_due:.2f}" if invoice and kind not in MUST_BILL else None,
    }


def _sentence(item):
    job = f"WO #{item['work_order_number']}" if item["work_order_number"] else f"Invoice {item['invoice_number']}"
    if item["kind"] == "UNBILLED":
        return f"{job} belum dibuatkan invoice"
    if item["kind"] == "DRAFT":
        return f"invoice {job} masih draf" if item["work_order_number"] else f"{job} masih draf"
    return f"{job} belum lunas, sisa {_rupiah(Decimal(item['amount']))}"


def _is_owner(user, organization_id):
    return user.memberships.filter(organization_id=organization_id, is_active=True, role="owner").exists()


def report_for(vehicle, user):
    """What is still open on this vehicle, and whether it stops a new job."""
    from apps.service.models import Vehicle

    this = Vehicle.objects.filter(pk=vehicle.pk)
    under_contract = this.filter(**UNDER_CONTRACT).exists()
    items = [] if under_contract else _items(this)
    others = _items(
        Vehicle.objects.filter(customer_id=vehicle.customer_id, organization_id=vehicle.organization_id)
        .exclude(pk=vehicle.pk)
        .exclude(pk__in=Vehicle.objects.filter(**UNDER_CONTRACT).values("pk"))
    )
    blocking = [item for item in items if item["kind"] != "NOT_DUE"]
    must_bill = [item for item in blocking if item["kind"] in MUST_BILL]
    message = ""
    if blocking:
        message = f"Pekerjaan sebelumnya belum beres: {'; '.join(_sentence(item) for item in blocking[:3])}"
        message += f"; dan {len(blocking) - 3} lainnya." if len(blocking) > 3 else "."
    return {
        "blocked": bool(blocking),
        "message": message,
        "under_contract": under_contract,
        "items": items,
        "other_vehicles": others,
        # The bill must exist before anyone can decide to wait for it.
        "can_override": bool(blocking) and not must_bill and _is_owner(user, vehicle.organization_id),
        "must_bill": bool(must_bill),
    }


def past_overrides(vehicle):
    rows = UnpaidJobOverride.objects.filter(vehicle=vehicle).select_related("allowed_by", "estimate", "work_order")
    return [{
        "date": safe_local_date(row.created_at).isoformat(),
        "allowed_by": row.allowed_by.full_name if row.allowed_by else None,
        "reason": row.reason,
        "amount": f"{row.amount:.2f}",
        "invoices": row.invoice_numbers,
        "estimate_number": row.estimate.number if row.estimate else None,
        "work_order_number": row.work_order.number if row.work_order else None,
    } for row in rows[:5]]


def clear_for_new_job(vehicle, *, user, reason="", estimate=None):
    """
    Raises UnpaidJobs when the vehicle may not start a new job. Returns the
    unsaved UnpaidJobOverride when the owner allows it (the caller links it to
    what it made and saves it in the same transaction), otherwise None.
    """
    report = report_for(vehicle, user)
    blocking = [item for item in report["items"] if item["kind"] != "NOT_DUE"]
    if estimate is not None and not report["must_bill"]:
        allowed = {pk for ids in estimate.unpaid_overrides.values_list("invoice_ids", flat=True) for pk in ids}
        blocking = [item for item in blocking if item["invoice_id"] not in allowed]
    if not blocking:
        return None

    reason = str(reason or "").strip()
    if not (reason and report["can_override"]):
        raise UnpaidJobs(report)
    return UnpaidJobOverride(
        organization_id=vehicle.organization_id, vehicle=vehicle, estimate=estimate, allowed_by=user, reason=reason,
        invoice_ids=[item["invoice_id"] for item in blocking],
        invoice_numbers=", ".join(item["invoice_number"] for item in blocking),
        amount=sum((Decimal(item["amount"]) for item in blocking), ZERO),
    )
