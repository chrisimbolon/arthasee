# =============================================================================
# === backend/apps/purchasing/views.py ===
# =============================================================================
"""
NOTE: TenantScopedAPIView's exact interface is confirmed against the
real apps/core/views.py, including the new get_organization() method
added alongside this delivery — see apps/core/PATCH_get_organization.md.
"""
from datetime import date

from apps.core.views import TenantScopedAPIView
from apps.inventory.models import Part
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response

from . import reports
from .models import (GoodsReceivedNote, GoodsReceivedNoteLineItem,
                     PurchaseOrder, PurchaseOrderLineItem, PurchaseReturn,
                     QuickPurchase, Supplier, SupplierInvoice,
                     SupplierPartCode)
from .serializers import (GoodsReceivedNoteRecordSerializer,
                          GoodsReceivedNoteSerializer,
                          PurchaseOrderAmendQuantitySerializer,
                          PurchaseOrderLineItemSerializer,
                          PurchaseOrderRecordSerializer,
                          PurchaseOrderSerializer,
                          PurchaseReturnRecordSerializer,
                          PurchaseReturnSerializer,
                          QuickPurchaseRecordSerializer,
                          QuickPurchaseSerializer,
                          SupplierInvoiceRecordSerializer,
                          SupplierInvoiceSerializer,
                          SupplierPartCodeSerializer,
                          SupplierPartCodeSetSerializer, SupplierSerializer)


class SupplierListCreateView(TenantScopedAPIView):
    """
    GET  /api/suppliers/  — list
    POST /api/suppliers/  — create

    Supplier has zero creation-time side effects (no sequence
    numbering, no events, no stock movement) — a plain ModelSerializer
    is enough, unlike GoodsReceivedNote/SupplierInvoice below, which
    both go through a real .record()/.receive() classmethod instead.
    """
    model = Supplier

    def get(self, request):
        suppliers = self.get_queryset()
        return Response({"success": True, "suppliers": SupplierSerializer(suppliers, many=True).data})

    def post(self, request):
        organization = self.get_organization()
        if organization is None:
            return Response(
                {"success": False, "message": "Anda belum tergabung dalam bengkel manapun."},
                status=status.HTTP_404_NOT_FOUND,
            )
        serializer = SupplierSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        supplier = serializer.save(organization=organization)
        return Response(
            {"success": True, "supplier": SupplierSerializer(supplier).data},
            status=status.HTTP_201_CREATED,
        )


class SupplierDetailView(TenantScopedAPIView):
    """GET /api/suppliers/<id>/"""
    model = Supplier

    def get(self, request, pk):
        supplier = self.get_object(pk)
        return Response({"success": True, "supplier": SupplierSerializer(supplier).data})

class PurchaseOrderListCreateView(TenantScopedAPIView):
    """
    GET  /api/purchase-orders/  — list
    POST /api/purchase-orders/  — create (single action — no PR, no
    approval routing; Made is the owner/operator, confirmed directly)

    Mirrors GoodsReceivedNoteListCreateView's exact tenant-resolution
    discipline — `supplier` and every line's `part` are resolved
    against the ACTING organization, never trusted directly.
    """
    model = PurchaseOrder

    def get(self, request):
        orders = (
            self.get_queryset()
            .select_related("supplier", "created_by")
            .prefetch_related("line_items__part")
        )
        return Response({"success": True, "purchase_orders": PurchaseOrderSerializer(orders, many=True).data})

    def post(self, request):
        organization = self.get_organization()
        if organization is None:
            return Response(
                {"success": False, "message": "Anda belum tergabung dalam bengkel manapun."},
                status=status.HTTP_404_NOT_FOUND,
            )

        input_serializer = PurchaseOrderRecordSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        data = input_serializer.validated_data

        supplier = Supplier.objects.filter(organization=organization, pk=data["supplier"]).first()
        if supplier is None:
            return Response(
                {"success": False, "message": "Supplier tidak ditemukan."},
                status=status.HTTP_404_NOT_FOUND,
            )

        lines = []
        for line in data["lines"]:
            part = Part.objects.filter(organization=organization, pk=line["part"]).first()
            if part is None:
                return Response(
                    {"success": False, "message": f"Part dengan id {line['part']} tidak ditemukan."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            lines.append({"part": part, "quantity_ordered": line["quantity_ordered"], "unit_cost": line["unit_cost"]})

        try:
            po = PurchaseOrder.create_order(
                organization=organization, supplier=supplier, lines=lines,
                order_date=data["order_date"], expected_date=data.get("expected_date"),
                notes=data.get("notes", ""), status=data.get("status", "ORDERED"),
                created_by=request.user,
            )
        except ValueError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {"success": True, "purchase_order": PurchaseOrderSerializer(po).data},
            status=status.HTTP_201_CREATED,
        )


class PurchaseOrderDetailView(TenantScopedAPIView):
    """GET /api/purchase-orders/<id>/"""
    model = PurchaseOrder

    def get(self, request, pk):
        po = self.get_object(pk)
        return Response({"success": True, "purchase_order": PurchaseOrderSerializer(po).data})


class PurchaseOrderCancelView(TenantScopedAPIView):
    """
    POST /api/purchase-orders/<id>/cancel/
    Real guard lives entirely in PurchaseOrder.cancel() itself — only
    DRAFT/ORDERED (zero real receipts) can be cancelled cleanly.
    """
    model = PurchaseOrder

    def post(self, request, pk):
        po = self.get_object(pk)
        try:
            po.cancel()
        except ValueError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"success": True, "purchase_order": PurchaseOrderSerializer(po).data})


class PurchaseOrderLineItemAmendView(TenantScopedAPIView):
    """
    POST /api/purchase-order-line-items/<id>/amend/
    The real, deliberate resolution path for the over-receiving hard
    block in GoodsReceivedNote.receive() — raises a PO line's own
    ceiling, on purpose, before a GRN is re-attempted. Real guard
    (can't drop below what's already been received) lives entirely
    in PurchaseOrderLineItem.amend_quantity() itself.
    """
    model = PurchaseOrderLineItem

    def post(self, request, pk):
        po_line = self.get_object(pk)
        input_serializer = PurchaseOrderAmendQuantitySerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        try:
            po_line.amend_quantity(input_serializer.validated_data["quantity_ordered"])
        except ValueError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"success": True, "purchase_order_line_item": PurchaseOrderLineItemSerializer(po_line).data})

class GoodsReceivedNoteListCreateView(TenantScopedAPIView):
    """
    GET  /api/goods-received-notes/  — list
    POST /api/goods-received-notes/  — record a delivery against an
    existing Purchase Order

    All real logic (the two hard-block guardrails, the price-variance
    warning, the PO status recompute, the real StockAdjustment side
    effect per line, the GoodsReceived event) lives in
    GoodsReceivedNote.receive() — this view is thin, and its only
    real job beyond calling that method is resolving `purchase_order`
    and every line's `purchase_order_line_item` against the ACTING
    organization specifically, never trusting the raw UUIDs a request
    supplies, plus surfacing receive()'s own price_variance_warnings
    attribute in the response.
    """
    model = GoodsReceivedNote

    def get(self, request):
        grns = (
            self.get_queryset()
            .select_related("supplier", "purchase_order", "received_by")
            .prefetch_related("line_items__part")
        )
        return Response({"success": True, "goods_received_notes": GoodsReceivedNoteSerializer(grns, many=True).data})

    def post(self, request):
        organization = self.get_organization()
        if organization is None:
            return Response(
                {"success": False, "message": "Anda belum tergabung dalam bengkel manapun."},
                status=status.HTTP_404_NOT_FOUND,
            )

        input_serializer = GoodsReceivedNoteRecordSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        data = input_serializer.validated_data

        purchase_order = PurchaseOrder.objects.filter(organization=organization, pk=data["purchase_order"]).first()
        if purchase_order is None:
            return Response(
                {"success": False, "message": "Purchase Order tidak ditemukan."},
                status=status.HTTP_404_NOT_FOUND,
            )

        lines = []
        for line in data["lines"]:
            po_line = PurchaseOrderLineItem.objects.filter(
                organization=organization, pk=line["purchase_order_line_item"],
            ).first()
            if po_line is None:
                return Response(
                    {
                        "success": False,
                        "message": f"Item PO dengan id {line['purchase_order_line_item']} tidak ditemukan.",
                    },
                    status=status.HTTP_404_NOT_FOUND,
                )
            lines.append({
                "purchase_order_line_item": po_line,
                "quantity": line["quantity"], "unit_cost": line["unit_cost"],
            })

        try:
            grn = GoodsReceivedNote.receive(
                organization=organization, purchase_order=purchase_order, lines=lines,
                received_at=data.get("received_at"),
                reference=data.get("reference", ""), notes=data.get("notes", ""),
                received_by=request.user,
            )
        except ValueError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                "success": True,
                "goods_received_note": GoodsReceivedNoteSerializer(grn).data,
                # Real, non-blocking price-variance warning — see
                # GoodsReceivedNote.receive()'s own docstring. Empty
                # list, never absent, when there's nothing to flag —
                # same "warnings key always present" contract already
                # used by apps.inventory.views.PartUsageListView.
                "warnings": getattr(grn, "price_variance_warnings", []),
            },
            status=status.HTTP_201_CREATED,
        )


class GoodsReceivedNoteDetailView(TenantScopedAPIView):
    """
    GET /api/goods-received-notes/<id>/ — read-only. GRNs are frozen
    documents, same discipline as Invoice — no PATCH/PUT here at all.
    """
    model = GoodsReceivedNote

    def get(self, request, pk):
        grn = self.get_object(pk)
        return Response({"success": True, "goods_received_note": GoodsReceivedNoteSerializer(grn).data})


class SupplierInvoiceListCreateView(TenantScopedAPIView):
    """
    GET  /api/supplier-invoices/  — list
    POST /api/supplier-invoices/  — record a supplier's bill

    Same tenant-scoped-resolution discipline as GoodsReceivedNote
    above — `supplier` and every id in `goods_received_note_ids` are
    resolved against the acting organization, never trusted directly.
    """
    model = SupplierInvoice

    def get(self, request):
        invoices = self.get_queryset().select_related("supplier").prefetch_related(
            *SupplierInvoice.BALANCE_PREFETCH,
        )
        return Response({"success": True, "supplier_invoices": SupplierInvoiceSerializer(invoices, many=True).data})

    def post(self, request):
        organization = self.get_organization()
        if organization is None:
            return Response(
                {"success": False, "message": "Anda belum tergabung dalam bengkel manapun."},
                status=status.HTTP_404_NOT_FOUND,
            )

        input_serializer = SupplierInvoiceRecordSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        data = input_serializer.validated_data

        supplier = Supplier.objects.filter(organization=organization, pk=data["supplier"]).first()
        if supplier is None:
            return Response(
                {"success": False, "message": "Supplier tidak ditemukan."},
                status=status.HTTP_404_NOT_FOUND,
            )

        grns = []
        for grn_id in data.get("goods_received_note_ids", []):
            grn = GoodsReceivedNote.objects.filter(organization=organization, pk=grn_id).first()
            if grn is None:
                return Response(
                    {"success": False, "message": f"GRN dengan id {grn_id} tidak ditemukan."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            grns.append(grn)

        try:
            invoice = SupplierInvoice.record(
                organization=organization, supplier=supplier, amount=data["amount"],
                invoice_date=data["invoice_date"], goods_received_notes=grns,
                supplier_invoice_number=data.get("supplier_invoice_number", ""),
                due_date=data.get("due_date"), notes=data.get("notes", ""),
                created_by=request.user,
            )
        except ValueError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {"success": True, "supplier_invoice": SupplierInvoiceSerializer(invoice).data},
            status=status.HTTP_201_CREATED,
        )


class SupplierInvoiceDetailView(TenantScopedAPIView):
    """GET /api/supplier-invoices/<id>/"""
    model = SupplierInvoice

    def get(self, request, pk):
        invoice = self.get_object(pk)
        return Response({"success": True, "supplier_invoice": SupplierInvoiceSerializer(invoice).data})


class SupplierInvoiceUploadAttachmentView(TenantScopedAPIView):
    """
    POST /api/supplier-invoices/<id>/attachment/
    Made's own confirmed request, 25 Aug meeting: a real file so the
    physical supplier invoice isn't lost. A SEPARATE endpoint from
    SupplierInvoiceRecordSerializer's own JSON creation flow —
    multipart file data and a structured JSON body don't mix cleanly
    in one request. Mirrors how apps.letters.IncomingLetter's own
    file field already works: the attachment is just one more field
    on the record, uploaded whenever it's actually ready, not
    necessarily the exact same moment the invoice's own numbers were
    entered.

    Explicit parser_classes here — a real file-upload endpoint must
    accept multipart/form-data regardless of whatever
    TenantScopedAPIView's own default parsers elsewhere might be.
    """
    model = SupplierInvoice
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, pk):
        invoice = self.get_object(pk)
        file_obj = request.FILES.get("attachment")
        if file_obj is None:
            return Response(
                {"success": False, "message": "File tidak ditemukan pada request."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        invoice.attachment = file_obj
        invoice.save(update_fields=["attachment"])
        return Response({"success": True, "supplier_invoice": SupplierInvoiceSerializer(invoice).data})

class PurchaseReturnListCreateView(TenantScopedAPIView):
    """
    GET  /api/purchase-returns/  — list
    POST /api/purchase-returns/  — record a return

    All real logic (the Case-A guard, the cumulative partial-return
    cap, the real StockAdjustment side effect per line, the
    PurchaseReturned event) lives in PurchaseReturn.create_return() —
    this view is thin, and its only real job beyond calling that
    method is resolving `goods_received_note` and every line's
    `grn_line_item` against the ACTING organization specifically,
    same tenant-scoped-resolution discipline as
    GoodsReceivedNoteListCreateView above.
    """
    model = PurchaseReturn

    def get(self, request):
        returns = (
            self.get_queryset()
            .select_related("goods_received_note", "created_by")
            .prefetch_related("line_items__goods_received_note_line_item__part")
        )
        return Response({"success": True, "purchase_returns": PurchaseReturnSerializer(returns, many=True).data})

    def post(self, request):
        organization = self.get_organization()
        if organization is None:
            return Response(
                {"success": False, "message": "Anda belum tergabung dalam bengkel manapun."},
                status=status.HTTP_404_NOT_FOUND,
            )

        input_serializer = PurchaseReturnRecordSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        data = input_serializer.validated_data

        grn = GoodsReceivedNote.objects.filter(organization=organization, pk=data["goods_received_note"]).first()
        if grn is None:
            return Response(
                {"success": False, "message": "GRN tidak ditemukan."},
                status=status.HTTP_404_NOT_FOUND,
            )

        lines = []
        for line in data["lines"]:
            grn_line = GoodsReceivedNoteLineItem.objects.filter(
                organization=organization, pk=line["grn_line_item"],
            ).first()
            if grn_line is None:
                return Response(
                    {"success": False, "message": f"Item GRN dengan id {line['grn_line_item']} tidak ditemukan."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            lines.append({"grn_line_item": grn_line, "quantity": line["quantity"]})

        try:
            purchase_return = PurchaseReturn.create_return(
                organization=organization, goods_received_note=grn, lines=lines,
                return_date=data.get("return_date"), reason=data["reason"],
                created_by=request.user,
            )
        except ValueError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {"success": True, "purchase_return": PurchaseReturnSerializer(purchase_return).data},
            status=status.HTTP_201_CREATED,
        )


class PurchaseReturnDetailView(TenantScopedAPIView):
    """
    GET /api/purchase-returns/<id>/ — read-only. Purchase returns are
    frozen documents, same discipline as GRN/Invoice — no PATCH/PUT.
    """
    model = PurchaseReturn

    def get(self, request, pk):
        purchase_return = self.get_object(pk)
        return Response({"success": True, "purchase_return": PurchaseReturnSerializer(purchase_return).data})

class SupplierReliabilityView(TenantScopedAPIView):
    """
    GET /api/purchasing/supplier-reliability/?since=YYYY-MM-DD&as_of=YYYY-MM-DD

    Defaults since to Jan 1 of the as_of year when not explicitly
    passed — deliberately NOT looking up the org's real
    AccountingPeriod (an apps.accounting concept) to derive a
    default here, since that would reintroduce the exact cross-
    domain reach this report was moved out of apps.accounting to
    avoid in the first place.
    """

    def get(self, request):
        organization = self.get_organization()
        if organization is None:
            return Response(
                {"success": False, "message": "Anda belum tergabung dalam bengkel manapun."},
                status=status.HTTP_404_NOT_FOUND,
            )

        as_of_raw = request.query_params.get("as_of")
        as_of = date.fromisoformat(as_of_raw) if as_of_raw else date.today()

        since_raw = request.query_params.get("since")
        since = date.fromisoformat(since_raw) if since_raw else date(as_of.year, 1, 1)

        data = reports.supplier_reliability(organization, since=since, as_of=as_of)
        return Response({"success": True, **data})


class SupplierPartCodeListCreateView(TenantScopedAPIView):
    """
    GET  /api/parts/<part_id>/supplier-codes/  — every supplier code
         on file for this part
    POST /api/parts/<part_id>/supplier-codes/  — set (create or
         update) one supplier's own code for this part

    Deliberately defined here, in apps.purchasing (SupplierPartCode's
    real domain home — a bridge between Part and Supplier, and
    Supplier is a purchasing concept), but MOUNTED under
    apps.inventory.urls, not this app's own urls.py — "everything
    about one specific part" stays under one consistent URL
    namespace even though the model lives in a different domain app.
    Mirrors PurchaseOrderLineItem's own reach into apps.inventory.Part
    in the opposite direction — cross-app reach for URL wiring is
    already an established pattern in this codebase.
    """
    model = SupplierPartCode

    def get(self, request, part_id):
        codes = self.get_queryset().filter(part_id=part_id).select_related("supplier")
        return Response({"success": True, "supplier_codes": SupplierPartCodeSerializer(codes, many=True).data})

    def post(self, request, part_id):
        organization = self.get_organization()
        if organization is None:
            return Response(
                {"success": False, "message": "Anda belum tergabung dalam bengkel manapun."},
                status=status.HTTP_404_NOT_FOUND,
            )

        part = Part.objects.filter(organization=organization, pk=part_id).first()
        if part is None:
            return Response({"success": False, "message": "Part tidak ditemukan."}, status=status.HTTP_404_NOT_FOUND)

        input_serializer = SupplierPartCodeSetSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        data = input_serializer.validated_data

        supplier = Supplier.objects.filter(organization=organization, pk=data["supplier"]).first()
        if supplier is None:
            return Response({"success": False, "message": "Supplier tidak ditemukan."}, status=status.HTTP_404_NOT_FOUND)

        code = SupplierPartCode.set_code(
            organization=organization, part=part, supplier=supplier, supplier_sku=data["supplier_sku"],
        )
        return Response(
            {"success": True, "supplier_code": SupplierPartCodeSerializer(code).data},
            status=status.HTTP_201_CREATED,
        )


class QuickPurchaseListCreateView(TenantScopedAPIView):
    """
    GET  /api/quick-purchases/  — list
    POST /api/quick-purchases/  — record a real, immediate spot
    purchase (Made's own confirmed exception, 25 Aug meeting: HARIAN/
    MINGGUAN parts skip PurchaseOrder -> GoodsReceivedNote entirely)

    All real logic — the stock/cost side (StockAdjustment,
    Part.cost_price "Last Cost") AND the GL posting side (Dr 1301 /
    Cr 1001-or-1101, via QuickPurchaseRecorded) — lives in
    QuickPurchase.record(). This view is thin, resolving `supplier`
    and every line's `part` against the ACTING organization
    specifically, same tenant-scoped-resolution discipline as every
    other List/Create view in this file.
    """
    model = QuickPurchase

    def get(self, request):
        purchases = (
            self.get_queryset()
            .select_related("supplier", "created_by")
            .prefetch_related("line_items__part")
        )
        return Response({"success": True, "quick_purchases": QuickPurchaseSerializer(purchases, many=True).data})

    def post(self, request):
        organization = self.get_organization()
        if organization is None:
            return Response(
                {"success": False, "message": "Anda belum tergabung dalam bengkel manapun."},
                status=status.HTTP_404_NOT_FOUND,
            )

        input_serializer = QuickPurchaseRecordSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        data = input_serializer.validated_data

        supplier = Supplier.objects.filter(organization=organization, pk=data["supplier"]).first()
        if supplier is None:
            return Response(
                {"success": False, "message": "Supplier tidak ditemukan."},
                status=status.HTTP_404_NOT_FOUND,
            )

        lines = []
        for line in data["lines"]:
            part = Part.objects.filter(organization=organization, pk=line["part"]).first()
            if part is None:
                return Response(
                    {"success": False, "message": f"Part dengan id {line['part']} tidak ditemukan."},
                    status=status.HTTP_404_NOT_FOUND,
                )
            lines.append({"part": part, "quantity": line["quantity"], "unit_cost": line["unit_cost"]})

        try:
            qp = QuickPurchase.record(
                organization=organization, supplier=supplier, lines=lines,
                payment_method=data.get("payment_method", QuickPurchase.PaymentMethod.CASH),
                purchased_at=data.get("purchased_at"),
                reference=data.get("reference", ""), notes=data.get("notes", ""),
                created_by=request.user,
            )
        except ValueError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {"success": True, "quick_purchase": QuickPurchaseSerializer(qp).data},
            status=status.HTTP_201_CREATED,
        )


class QuickPurchaseDetailView(TenantScopedAPIView):
    """
    GET /api/quick-purchases/<id>/ — read-only. Frozen document, same
    discipline as GoodsReceivedNote — no PATCH/PUT endpoint exists.
    """
    model = QuickPurchase

    def get(self, request, pk):
        qp = self.get_object(pk)
        return Response({"success": True, "quick_purchase": QuickPurchaseSerializer(qp).data})
