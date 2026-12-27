# =============================================================================
# === backend/apps/workorders/action_items.py ===
# =============================================================================
"""
14 Dec 2026 — "Perlu tindakan Anda" (owner dashboard on the phone).

Pak Made's ask: act from his phone, not only look. This is the one list of
things that are waiting for the owner right now, shared by the Ringkasan
card and the count badges on the sidebar / phone bottom bar:

  - estimates waiting for approval  (Estimate.status == "PENDING")
  - work orders ready to close      (WorkOrder.status == "QC") — every job
    goes through QC before it can be closed (WorkOrder.close()), and Made
    does QC himself, so a WO sitting in QC is a WO waiting for him.
  - finished jobs without an issued invoice (27 Dec 2026) — nobody can pay a
    bill that was never made, and the vehicle can't start a new job until it
    is (unpaid_jobs.py). Vehicles under an active contract are left out.

Stok Perlu Diisi travels with it as a count only, with the exact same rule
as GET /api/parts/restock-alerts/ (needs_restock_q), so the badge and the
card can never disagree.

Read-only. Approving and closing still go through the existing endpoints
(POST /api/estimates/<id>/approve/, POST /api/work-orders/<id>/close/), so
every rule those already enforce — readiness gate, PENDING check, QC-only
close, mechanic required, open accounting period — keeps applying.
"""
from decimal import Decimal

from apps.core.views import TenantScopedAPIView
from rest_framework import status
from rest_framework.response import Response

from .models import WorkOrder

# How many rows of each kind the card lists. Counts are always the full
# number; the card links to the full list for the rest.
RESULTS_LIMIT = 5

ZERO = Decimal("0")


def _money(value):
    return f"{value:.2f}"


def _pending_estimates(org):
    from apps.estimates.models import Estimate

    pending = Estimate.objects.filter(organization=org, status="PENDING")
    count = pending.count()
    rows = (
        pending
        .select_related("vehicle", "vehicle__customer")
        .prefetch_related("line_items")
        # Newest first: the customer who is still at the counter.
        .order_by("-created_at", "-sequence_number")[:RESULTS_LIMIT]
    )
    results = []
    for estimate in rows:
        lines = list(estimate.line_items.all())
        total = sum((line.quantity * line.unit_price for line in lines), ZERO)
        vehicle = estimate.vehicle
        results.append({
            "id": str(estimate.id),
            "number": estimate.number,
            "vehicle_id": str(vehicle.id),
            "vehicle_plate": vehicle.plate_number,
            "vehicle_model": vehicle.model,
            "customer_name": vehicle.customer.name,
            "total": _money(total),
            "line_count": len(lines),
            "created_at": estimate.created_at,
        })
    return {"count": count, "results": results}


def _work_orders_in_qc(org):
    in_qc = WorkOrder.objects.filter(organization=org, status="QC")
    count = in_qc.count()
    rows = (
        in_qc
        .select_related("vehicle", "vehicle__customer", "assigned_to")
        # Oldest first: the car that has been waiting longest. updated_at is
        # the last change to the WO — normally the move into QC (an edit to
        # the WO while it sits in QC moves it later, which is fine for an
        # ordering).
        .order_by("updated_at", "sequence_number")[:RESULTS_LIMIT]
    )
    results = []
    for order in rows:
        vehicle = order.vehicle
        results.append({
            "id": str(order.id),
            "number": order.number,
            "vehicle_id": str(vehicle.id),
            "vehicle_plate": vehicle.plate_number,
            "vehicle_model": vehicle.model,
            "customer_name": vehicle.customer.name,
            "assigned_to_name": order.assigned_to.name if order.assigned_to_id else None,
            # WorkOrder.close() refuses a WO with no responsible mechanic;
            # the card sends Made to the WO page instead of a dead button.
            "can_close": order.assigned_to_id is not None,
            "waiting_since": order.updated_at,
        })
    return {"count": count, "results": results}


def _finished_not_billed(org):
    from apps.service.models import Vehicle

    from .list_filters import PAYMENT_FILTERS
    from .unpaid_jobs import UNDER_CONTRACT

    waiting = (
        WorkOrder.objects.filter(organization=org, status="DONE", service_record__isnull=False)
        .filter(PAYMENT_FILTERS["UNBILLED"])
        .exclude(vehicle__in=Vehicle.objects.filter(**UNDER_CONTRACT))
    )
    # Oldest first: the bill that has been forgotten longest.
    rows = (
        waiting.select_related("vehicle", "vehicle__customer", "service_record", "service_record__invoice")
        .order_by("service_record__service_date", "sequence_number")[:RESULTS_LIMIT]
    )
    results = []
    for order in rows:
        invoice = getattr(order.service_record, "invoice", None)
        results.append({
            "id": str(order.id),
            "number": order.number,
            "vehicle_id": str(order.vehicle_id),
            "vehicle_plate": order.vehicle.plate_number,
            "customer_name": order.vehicle.customer.name,
            "service_record_id": str(order.service_record_id),
            "service_date": order.service_record.service_date,
            "invoice_id": str(invoice.id) if invoice else None,  # a draft
        })
    return {"count": waiting.count(), "results": results}


def _restock_counts(org):
    from apps.inventory.models import Part
    from apps.inventory.stock_alerts import AlertThresholds, needs_restock_q

    thresholds = AlertThresholds.for_organization(org)
    parts = Part.objects.filter(organization=org).filter(needs_restock_q(thresholds))
    return {
        "count": parts.count(),
        "out_of_stock_count": parts.filter(current_stock__lte=0).count(),
    }


def owner_action_items(org):
    estimates = _pending_estimates(org)
    work_orders = _work_orders_in_qc(org)
    unbilled = _finished_not_billed(org)
    return {
        # What the Work Order badge shows: jobs waiting for someone to act.
        "total": estimates["count"] + work_orders["count"] + unbilled["count"],
        "estimates_pending": estimates,
        "work_orders_ready": work_orders,
        "jobs_unbilled": unbilled,
        "restock": _restock_counts(org),
    }


class DashboardActionItemsView(TenantScopedAPIView):
    """
    GET /api/dashboard/action-items/ — see the module docstring.
    Same membership-scoped organization lookup as /api/parts/restock-alerts/.
    """
    model = WorkOrder

    def get(self, request):
        org = self.get_organization()
        if org is None:
            return Response(
                {"success": False, "message": "Anda belum tergabung dalam bengkel manapun."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response({"success": True, **owner_action_items(org)})
