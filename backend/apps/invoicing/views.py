# =============================================================================
# === backend/apps/invoicing/views.py ===
# =============================================================================
from decimal import Decimal

from apps.accounting.services.readiness import readiness_block_response
from apps.core.views import TenantScopedAPIView
from apps.inventory.models import Part
from apps.service.models import ServiceRecord
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from rest_framework import status
from rest_framework.response import Response

from .models import Invoice, InvoiceLineItem
from .pdf import build_invoice_pdf
from .serializers import InvoiceSerializer


# 15 Dec 2026 — the statuses a payment can be recorded against (?status=UNPAID).
UNPAID_STATUSES = ("ISSUED", "PARTIALLY_PAID")


class InvoiceListView(TenantScopedAPIView):
    """
    GET /api/invoices/?status=&overdue=true&search=

    15 Sep 2026 — real, previously-missing global invoice list. Every
    other real invoice-facing surface in this app (Riwayat Servis on
    vehicle-detail, a Work Order's own linked invoice) only ever
    shows ONE invoice at a time, tied to its own real ServiceRecord —
    this is the first real "every invoice for this shop" view, the
    real backend this whole feature needed before any frontend list
    page could exist.

    Deliberately NO pagination in v1 — matches the established
    convention every other list view in this codebase already
    follows (JournalEntryListView, PartListView, CustomerListView,
    etc., none of which paginate) — a deliberate future addition if
    invoice volume ever makes it a real problem, not guessed at now.

    `overdue=true` is a real, independent filter, never folded into
    `status` — mirrors Invoice.is_overdue's own real design (models.py):
    an invoice can be BOTH PARTIALLY_PAID and overdue at once, a
    combination a single status filter can't express. Applied in
    Python, not as a queryset filter — is_overdue is a computed
    property, not a real DB column, same "small per-shop list,
    simpler than a queryset annotation" reasoning
    PartListView.get()'s own low_stock filter already uses for its
    own computed properties.

    `search` matches customer name, plate number, or invoice number
    — the three real things a front-desk staffer would actually
    search by, mirroring the exact fields already frozen as
    snapshots on Invoice itself (customer_name_snapshot,
    license_plate_snapshot) plus the invoice's own real number.
    """
    model = Invoice

    def get(self, request):
        invoices = (
            self.get_queryset()
            .select_related("created_by")
            .prefetch_related("line_items", "payments")
        )

        status_filter = request.query_params.get("status")
        if status_filter in dict(Invoice.STATUS_CHOICES):
            invoices = invoices.filter(status=status_filter)
        elif status_filter == "UNPAID":
            # 15 Dec 2026 — "Catat Bayar" on the phone (Phase 4): every
            # invoice a payment can still be recorded against —
            # Diterbitkan + Dibayar Sebagian. Draf can't take a payment
            # yet; Lunas / Dibatalkan never again.
            invoices = invoices.filter(status__in=UNPAID_STATUSES)

        search = request.query_params.get("search")
        if search:
            invoices = invoices.filter(
                Q(customer_name_snapshot__icontains=search)
                | Q(license_plate_snapshot__icontains=search)
                | Q(number__icontains=search)
            )

        invoices = invoices.order_by("-created_at")

        # is_overdue is a real Python property, not filterable at the
        # DB layer — evaluated here, after every real DB-level filter
        # above has already narrowed the queryset down.
        if request.query_params.get("overdue") == "true":
            invoices = [inv for inv in invoices if inv.is_overdue]

        return Response({
            "success": True,
            "count": len(invoices),
            "invoices": InvoiceSerializer(invoices, many=True).data,
        })

class InvoiceCreateView(TenantScopedAPIView):
    """
    POST /api/service-records/<service_record_id>/invoice/

    Creates the Invoice and every InvoiceLineItem in one atomic
    transaction: every existing PartUsage on this ServiceRecord
    becomes a "part" line, snapshotting the price PartUsage itself
    already locked in at usage time — not re-reading Part.unit_price,
    which could have changed since. Any labor lines supplied in the
    request body become "labor" lines.

    Nothing here touches inventory stock — that already happened the
    moment each PartUsage was created. This step only reads and
    freezes what's already true; it must never deduct twice.

    Body: { "labor_lines": [{"description": str, "quantity": num, "unit_price": num}, ...] }
    labor_lines is optional — an invoice can be all parts, all labor,
    or a mix.
    """
    model = Invoice

    def post(self, request, service_record_id):
        service_record = self._get_service_record(request, service_record_id)
        if service_record is None:
            return Response(
                {"success": False, "message": "Catatan servis tidak ditemukan."},
                status=status.HTTP_404_NOT_FOUND,
            )
        if hasattr(service_record, "invoice"):
            return Response(
                {"success": False, "message": "Catatan servis ini sudah memiliki invoice."},
                status=status.HTTP_409_CONFLICT,
            )

        labor_lines = request.data.get("labor_lines", [])

        try:
            with transaction.atomic():
                # 15 Sep 2026 — real, optional due_date at creation
                # time. request.data.get("due_date") is None when the
                # key is absent — the real, honest "no due date set"
                # default the model field itself already establishes
                # (null=True), not a special case handled here.
                invoice = Invoice.objects.create(
                    service_record=service_record, created_by=request.user,
                    due_date=request.data.get("due_date"),
                )

                for pu in service_record.part_usages.select_related("part").all():
                    InvoiceLineItem.objects.create(
                        invoice=invoice, kind="part",
                        description=pu.part.name, quantity=pu.quantity,
                        unit_price=pu.unit_price_at_time, part=pu.part,
                        # 22 Oct 2026 (Phase 21, Task C2) -- the cost this
                        # part left stock at on the WO, so a later "Dikembalikan
                        # ke stok" on the draft reverses exactly that.
                        unit_cost=invoice._work_order_unit_cost(pu.part_id),
                    )

                for line in labor_lines:
                    InvoiceLineItem.objects.create(
                        invoice=invoice, kind="labor",
                        description=line.get("description", "Jasa"),
                        quantity=line.get("quantity", 1),
                        unit_price=line.get("unit_price", 0),
                    )
        except ValueError as e:
            # Raised by Invoice.save() for either of two real,
            # actionable setup problems, not a server bug — so both
            # belong in a 400 the frontend can display, not a raw
            # 500: the organization has no invoice_code configured,
            # or (added 31 Jul, Made's own hard requirement) the
            # originating WorkOrder has no mechanic assigned yet.
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {"success": True, "invoice": InvoiceSerializer(invoice).data},
            status=status.HTTP_201_CREATED,
        )

    def _get_service_record(self, request, service_record_id):
        # Deliberately not self.get_queryset() — that filters by
        # self.model, which is Invoice here, not ServiceRecord. Same
        # tenant-scoping logic as TenantScopedAPIView, applied to the
        # actual model this lookup needs.
        user = request.user
        if user.role == "super_admin":
            qs = ServiceRecord.objects.all()
        else:
            org_ids = user.memberships.filter(is_active=True).values_list("organization_id", flat=True)
            qs = ServiceRecord.objects.filter(organization_id__in=org_ids)
        return qs.filter(pk=service_record_id).select_related("vehicle__customer").first()


class InvoiceSuggestedLaborLinesView(TenantScopedAPIView):
    """
    GET /api/service-records/<service_record_id>/invoice/suggested-lines/

    19 Oct 2026 (Phase 21, Task 21.2). Read-only: suggests the jasa
    lines for the "Buat Invoice" form, priced from the approved
    Estimate (Chris/Made, 16 Oct). Writes nothing -- the form shows
    them editable, and only InvoiceCreateView's POST creates anything.
    Same "suggested, never automatic" shape as Cheat Sheet section 15.
    See apps.invoicing.suggestions for the matching rules.
    """
    model = Invoice

    def get(self, request, service_record_id):
        # Same tenant-scoped lookup as InvoiceCreateView -- reused, not copied.
        service_record = InvoiceCreateView._get_service_record(self, request, service_record_id)
        if service_record is None:
            return Response(
                {"success": False, "message": "Catatan servis tidak ditemukan."},
                status=status.HTTP_404_NOT_FOUND,
            )
        from .suggestions import suggested_labor_lines
        lines = [
            {
                **line,
                # Strings, never floats, for money on the wire (Cheat Sheet section 5).
                "quantity": str(line["quantity"]),
                "unit_price": None if line["unit_price"] is None else str(line["unit_price"]),
            }
            for line in suggested_labor_lines(service_record)
        ]
        return Response({"success": True, "labor_lines": lines})


class InvoiceDetailView(TenantScopedAPIView):
    """
    GET /api/invoices/<id>/ — read-only. Invoices are frozen
    documents; there is deliberately no PUT/PATCH here for financial
    content, only the dedicated status endpoint below.
    """
    model = Invoice

    def get(self, request, pk):
        invoice = self.get_object(pk)
        data = InvoiceSerializer(invoice).data
        if invoice.status == "DRAFT":
            # 27 Dec 2026 — "Tambah part" fills in the price agreed on the
            # estimate. Only here, not in the serializer: the invoice list
            # would run extra queries for every row.
            price_group = invoice.job_price_group()
            data = {
                **data,
                "agreed_part_prices": {
                    str(part_id): str(price) for part_id, price in invoice.agreed_part_prices().items()
                },
                # Parts and jasa added here are priced in this group.
                "price_group": str(price_group.pk) if price_group else None,
            }
        return Response({"success": True, "invoice": data})


class InvoiceStatusUpdateView(TenantScopedAPIView):
    """
    PATCH /api/invoices/<id>/status/

    "PAID" is not an accepted value here at all — Chris's own
    explicit call: PAID must only ever be system-derived, set the
    moment apps.payments.models.Payment.record() sees balance_due
    actually reach zero — never a human's typed claim with no
    relationship to real money received.

    UPDATED — DRAFT is now a one-way exit. Once an invoice leaves
    DRAFT (to ISSUED or CANCELLED), it can never be PATCHed back to
    DRAFT. This closes a real gap: without it, ISSUED -> DRAFT ->
    ISSUED again would fire InvoiceIssued (see below) a second time
    for the same invoice, double-recognizing revenue. Chris's own
    explicit call, once this was surfaced — not assumed silently.

    Manually settable values are DRAFT (only from DRAFT itself, i.e.
    a no-op), ISSUED, and CANCELLED. CANCELLED is additionally
    blocked if real payments already exist against the invoice — see
    the existing comment on that check below, unchanged from before.

    Line items, prices, and snapshots stay frozen regardless of how
    many times status changes — status is workflow metadata, not
    financial content, same distinction as before.
    """
    model = Invoice

    MANUALLY_SETTABLE_STATUSES = {"DRAFT", "ISSUED", "CANCELLED"}

    def patch(self, request, pk):
        invoice = self.get_object(pk)
        new_status = request.data.get("status")
        old_status = invoice.status

        # 15 Sep 2026 -- PARTIALLY_PAID joins PAID here: both are
        # exclusively system-derived by Payment.record() itself
        # (apps.payments.models), same "never a human's typed claim
        # with no relationship to real money received" reasoning that
        # already applied to PAID alone.
        if new_status in ("PAID", "PARTIALLY_PAID"):
            return Response(
                {
                    "success": False,
                    "message": (
                        "Status 'Lunas'/'Dibayar Sebagian' tidak bisa diatur secara "
                        "manual — catat pembayaran melalui endpoint pembayaran "
                        "(/api/invoices/<id>/payments/), status akan berubah "
                        "otomatis sesuai sisa tagihan."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if new_status not in self.MANUALLY_SETTABLE_STATUSES:
            return Response(
                {"success": False, "message": "Status tidak valid."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 17 Sep 2026 -- Brand-New Workshop Readiness, Step 7. Checked
        # here, scoped to ISSUED specifically -- see this file's own
        # header note for why CANCELLED and the DRAFT no-op are
        # deliberately never gated by this.
        if new_status == "ISSUED":
            blocked = readiness_block_response(invoice.organization)
            if blocked is not None:
                return blocked
        if new_status == "DRAFT" and old_status != "DRAFT":
            return Response(
                {
                    "success": False,
                    "message": (
                        "Invoice sudah pernah diterbitkan atau dibatalkan — "
                        "tidak bisa dikembalikan ke status Draf."
                    ),
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        # 26 Dec 2026 — only a draft can be issued. A cancelled invoice set
        # back to ISSUED would be payable again with no revenue and no
        # receivable in the ledger; a paid one would lose its status.
        if new_status == "ISSUED" and old_status not in ("DRAFT", "ISSUED"):
            return Response(
                {
                    "success": False,
                    "message": (
                        f"Invoice berstatus '{invoice.get_status_display()}' tidak bisa "
                        f"diterbitkan lagi."
                    ),
                },
                status=status.HTTP_409_CONFLICT,
            )
        if new_status == "CANCELLED" and invoice.payments.exists():
            return Response(
                {
                    "success": False,
                    "message": (
                        "Invoice ini sudah memiliki pembayaran tercatat — "
                        "tidak bisa dibatalkan langsung melalui endpoint ini. "
                        "Gunakan endpoint refund "
                        "(POST /api/invoices/<id>/refund/) untuk memproses "
                        "pengembalian dana sekaligus membatalkan invoice ini."
                    ),
                },
                status=status.HTTP_409_CONFLICT,
            )

        with transaction.atomic():
            # 22 Oct 2026 (Phase 21, Task C1) -- lock this invoice's row and
            # re-check its status before changing it. Invoice.add/update/
            # remove_labor_line() take the same lock, so a jasa can never be
            # added between the InvoiceIssued total being computed below and
            # the status becoming ISSUED -- and two clicks can't both issue.
            locked_status = (
                Invoice.objects.select_for_update().values_list("status", flat=True).get(pk=invoice.pk)
            )
            if locked_status != old_status:
                return Response(
                    {"success": False, "message": "Status invoice baru saja berubah — muat ulang halaman ini."},
                    status=status.HTTP_409_CONFLICT,
                )
            invoice.status = new_status
            invoice.save(update_fields=["status"])

            # Sprint 2, Task 2.1 — revenue recognition fires exactly
            # once, at the real DRAFT -> ISSUED transition. The DRAFT
            # one-way guard above is what makes "exactly once" an
            # actual guarantee rather than just an intention — without
            # it, this same `if` would fire again on a later re-issue.
            if old_status == "DRAFT" and new_status == "ISSUED":
                from apps.core.events.bus import default_bus
                from apps.invoicing.events import InvoiceIssued

                # Computed the same way Invoice.subtotal itself already
                # does — sum() over the .subtotal property, not a DB
                # aggregate — consistent with that existing idiom.
                service_amount = sum(
                    (li.subtotal for li in invoice.line_items.filter(kind="labor")),
                    Decimal("0"),
                )
                parts_amount = sum(
                    (li.subtotal for li in invoice.line_items.filter(kind="part")),
                    Decimal("0"),
                )
                event = InvoiceIssued(
                    organization_id=invoice.organization_id,
                    invoice_id=invoice.id,
                    service_amount=service_amount,
                    parts_amount=parts_amount,
                    total=service_amount + parts_amount,
                    line_item_count=invoice.line_items.count(),
                )
                # Task 2.3, Half A's own reason this field exists —
                # the one durable reference a later cancellation needs
                # to find and reverse this exact posting. Saved BEFORE
                # publish() so it's durable even if publish() itself
                # ever changed behavior — event_id is generated at
                # construction time above, not by publish() itself.
                invoice.issued_event_id = event.event_id
                invoice.save(update_fields=["issued_event_id"])
                default_bus.publish(event)

            # Task 2.3, Half A — the unpaid-cancellation reversal.
            # Deliberately scoped to old_status == "ISSUED" only: a
            # DRAFT invoice cancelled directly never had anything
            # posted for it (InvoiceIssued never fired), so publishing
            # a cancellation event for it would just be audit-trail
            # noise with nothing to reverse. The CANCELLED-with-
            # payments guard above already keeps this branch
            # unpaid-only — a paid refund is Task 2.3 Half B, not yet
            # built, and still hits that guard's 409 today.
            if new_status == "CANCELLED" and old_status == "ISSUED":
                from apps.core.events.bus import default_bus
                from apps.invoicing.events import InvoiceCancelled

                # 8 Sep 2026 — real fix: cancelled_by was never passed
                # here at all, so cancellations.reverse_for_event()'s
                # own real actor-resolution logic (already correct —
                # see its own dedicated coverage) had nothing to
                # resolve, and every real, HTTP-triggered cancellation
                # reversal landed with created_by=None regardless of
                # who actually clicked cancel.
                default_bus.publish(InvoiceCancelled(
                    organization_id=invoice.organization_id,
                    invoice_id=invoice.id,
                    issued_event_id=invoice.issued_event_id,
                    cancelled_by=request.user.id,
                ))

        return Response({"success": True, "invoice": InvoiceSerializer(invoice).data})


class InvoicePdfView(TenantScopedAPIView):
    """
    GET /api/invoices/<id>/receipt.pdf
    Made's own ask, 31 Jul: a real, downloadable PDF for LUNAS
    invoices, so SA/cashier can forward it themselves via their own
    WhatsApp — same manual-download pattern already built for
    Estimate quotations, not automated sending.

    Confirmed with Chris: hard-gated to PAID only, not available for
    any other status — a DRAFT/ISSUED invoice isn't yet a finished
    receipt, and a CANCELLED one shouldn't be handed to a customer as
    if it were still valid. Enforced here, not just hidden in the
    frontend — a real API consumer hitting this URL directly must
    still be blocked regardless of what any UI button shows.

    This gate is now meaningfully stronger than before — PAID can
    only be reached via Payment.record() actually zeroing out
    balance_due (see InvoiceStatusUpdateView above), so a PDF served
    from here now genuinely corresponds to money received, not just
    a status field someone set by hand.

    Returns a raw HttpResponse, not a DRF Response — same reasoning
    already established for ContractExportTerminView and
    EstimateQuotationPdfView: a real file, not JSON, and DRF's own
    finalize_response() passes any HttpResponseBase through unchanged.
    """
    model = Invoice

    def get(self, request, pk):
        invoice = self.get_object(pk)
        if invoice.status != "PAID":
            return Response(
                {"success": False, "message": "PDF hanya tersedia untuk invoice yang sudah Lunas."},
                status=status.HTTP_409_CONFLICT,
            )
        # 8 Sep 2026 — real fix: org_address was never passed at all,
        # so the PDF header only ever showed the shop name, never its
        # address, even though the real invoice-detail web page has
        # always shown both — see build_invoice_pdf's own updated
        # docstring in pdf.py for the full reasoning.
        pdf_bytes = build_invoice_pdf(
            invoice, org_name=invoice.organization.name, org_address=invoice.organization.address,
            org_logo=invoice.organization.logo,
        )

        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        # invoice.number genuinely contains slashes ("INV/REG/AM/0004/
        # 2026") — would break as a raw filename on a real filesystem.
        # Verified directly against the real format before writing
        # this, not assumed safe — same class of bug already caught
        # once before with a contract title.
        safe_number = "".join(c if c.isalnum() or c in " -_" else "_" for c in invoice.number)
        response["Content-Disposition"] = f'attachment; filename="Invoice_{safe_number}.pdf"'
        return response


# ── 22 Oct 2026 (Phase 21, Task C1) — jasa lines on a DRAFT invoice ──
# Made's note, 12 Sep: a draft invoice can still gain or lose jasa. No
# ledger effect until issue (InvoiceIssued reads the lines then), so no
# readiness gate here (Cheat Sheet section 13, decided explicitly). The
# real rules live in Invoice.add/update/remove_labor_line() — these views
# only translate. Part lines are Task C2.
_NOT_DRAFT_MESSAGE = "Invoice sudah diterbitkan atau dibatalkan — jasa tidak bisa diubah lagi."


def _labor_fields(data):
    return {
        "description": data.get("description"),
        "quantity": data.get("quantity", 1),
        "unit_price": data.get("unit_price"),
    }


class InvoiceLaborLineListView(TenantScopedAPIView):
    """POST /api/invoices/<id>/line-items/  {"description", "quantity", "unit_price"}"""
    model = Invoice

    def post(self, request, pk):
        invoice = self.get_object(pk)
        if invoice.status != "DRAFT":
            return Response({"success": False, "message": _NOT_DRAFT_MESSAGE}, status=status.HTTP_409_CONFLICT)
        try:
            invoice.add_labor_line(**_labor_fields(request.data))
        except ValueError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        invoice = Invoice.objects.get(pk=invoice.pk)
        return Response({"success": True, "invoice": InvoiceSerializer(invoice).data}, status=status.HTTP_201_CREATED)


class InvoiceLaborLineDetailView(TenantScopedAPIView):
    """
    PATCH  /api/invoices/line-items/<id>/  {"description", "quantity", "unit_price"}
    DELETE /api/invoices/line-items/<id>/
    Jasa lines on a DRAFT invoice only.
    """
    model = InvoiceLineItem

    def _check(self, line):
        if line.invoice.status != "DRAFT":
            return Response({"success": False, "message": _NOT_DRAFT_MESSAGE}, status=status.HTTP_409_CONFLICT)
        if line.kind != "labor":
            return Response(
                {"success": False, "message": "Baris part belum bisa diubah dari invoice — ubah lewat work order."},
                status=status.HTTP_409_CONFLICT,
            )
        return None

    def patch(self, request, pk):
        line = self.get_object(pk)
        blocked = self._check(line)
        if blocked is not None:
            return blocked
        try:
            line.invoice.update_labor_line(line, **_labor_fields(request.data))
        except ValueError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        invoice = Invoice.objects.get(pk=line.invoice_id)
        return Response({"success": True, "invoice": InvoiceSerializer(invoice).data})

    def delete(self, request, pk):
        line = self.get_object(pk)
        blocked = self._check(line)
        if blocked is not None:
            return blocked
        invoice_id = line.invoice_id
        try:
            line.invoice.remove_labor_line(line)
        except ValueError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        invoice = Invoice.objects.get(pk=invoice_id)
        return Response({"success": True, "invoice": InvoiceSerializer(invoice).data})


# ── 22 Oct 2026 (Phase 21, Task C2) — parts on a DRAFT invoice ──
# Adding a part and returning one to stock both post to the ledger
# (InvoicePartAdjusted), so both go through the readiness gate first
# (Cheat Sheet section 13, decided explicitly). "Tidak ditagih" moves
# nothing, so it does not. The real rules live in Invoice.add_part_line()
# / return_part_line() / mark_part_not_charged().
_NOT_DRAFT_PART_MESSAGE = "Invoice sudah diterbitkan atau dibatalkan — part tidak bisa diubah lagi."


class InvoicePartLineListView(TenantScopedAPIView):
    """POST /api/invoices/<id>/part-lines/  {"part": <id>, "quantity": n, "unit_price": optional}"""
    model = Invoice

    def post(self, request, pk):
        invoice = self.get_object(pk)
        if invoice.status != "DRAFT":
            return Response({"success": False, "message": _NOT_DRAFT_PART_MESSAGE}, status=status.HTTP_409_CONFLICT)
        blocked = readiness_block_response(invoice.organization)
        if blocked is not None:
            return blocked
        try:
            part = Part.objects.filter(pk=request.data.get("part"), organization=invoice.organization).first()
        except (DjangoValidationError, ValueError):
            part = None
        if part is None:
            return Response({"success": False, "message": "Part tidak ditemukan."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            invoice.add_part_line(
                part=part, quantity=request.data.get("quantity", 1), unit_price=request.data.get("unit_price"),
            )
        except ValueError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        invoice = Invoice.objects.get(pk=invoice.pk)
        return Response({"success": True, "invoice": InvoiceSerializer(invoice).data}, status=status.HTTP_201_CREATED)


class InvoicePartLineActionView(TenantScopedAPIView):
    """
    POST /api/invoices/part-lines/<id>/return/       "Dikembalikan ke stok"
    POST /api/invoices/part-lines/<id>/not-charged/  "Tidak ditagih"
    Optional body {"quantity": n} (23 Oct 2026) — only n of the line; omitted
    = the whole line. Fluids can't be returned partly (the model refuses).
    """
    model = InvoiceLineItem

    def post(self, request, pk, action):
        line = self.get_object(pk)
        if action not in ("return", "not-charged"):
            return Response({"success": False, "message": "Aksi tidak dikenal."}, status=status.HTTP_404_NOT_FOUND)
        if line.kind != "part":
            return Response({"success": False, "message": "Hanya baris part."}, status=status.HTTP_409_CONFLICT)
        invoice = line.invoice
        if invoice.status != "DRAFT":
            return Response({"success": False, "message": _NOT_DRAFT_PART_MESSAGE}, status=status.HTTP_409_CONFLICT)
        try:
            if action == "return":
                blocked = readiness_block_response(invoice.organization)
                if blocked is not None:
                    return blocked
                invoice.return_part_line(line, quantity=request.data.get("quantity"))
            else:
                invoice.mark_part_not_charged(line, quantity=request.data.get("quantity"))
        except ValueError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        invoice = Invoice.objects.get(pk=invoice.pk)
        return Response({"success": True, "invoice": InvoiceSerializer(invoice).data})
