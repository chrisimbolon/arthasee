# =============================================================================
# === backend/apps/inventory/views.py ===
# =============================================================================
from apps.core.views import TenantScopedAPIView
from apps.organizations.models import Organization
from apps.service.models import ServiceRecord
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import ProtectedError, Q, prefetch_related_objects
from rest_framework import status
from rest_framework.response import Response

from . import fitment, reports
from .group_prices import set_group_prices
from .models import Part, PartUsage, StockAdjustment, StockOpnameSession
from .serializers import (PartFieldChangeSerializer, PartSerializer,
                          PartUsageSerializer, StockAdjustmentSerializer,
                          StockOpnameSessionSerializer)
from .stock_alerts import (AlertThresholds, needs_restock_filter,
                           parts_needing_restock)


class PartListView(TenantScopedAPIView):
    """
    GET/POST /api/parts/
    ?search= filters by name or SKU.
    ?low_stock=true — the parts that need restocking ("Stok Perlu
    Diisi"), by each part's stock_alert_level and its shop's own tier
    numbers. 12 Dec 2026: the rule lives in apps/inventory/
    stock_alerts.py, shared with stock_summary() and the Ringkasan card;
    the old HARIAN exclusion is retired (a part that should never alert
    is now stock_alert_level=NOT_STOCKED).
    """
    model = Part

    def get(self, request):
        # prefetch: PartSerializer lists each part's fitment (12 Dec 2026).
        parts = self.get_queryset().order_by("name").prefetch_related("fitments", "group_prices")
        search = request.query_params.get("search")
        if search:
            parts = parts.filter(Q(name__icontains=search) | Q(sku__icontains=search))
        # Each shop in this queryset (a super_admin can see several) with
        # its own tier numbers, read once — not once per part.
        organizations = Organization.objects.filter(
            id__in=parts.order_by().values("organization_id")
        )
        if request.query_params.get("low_stock") == "true":
            parts = parts.filter(needs_restock_filter(organizations))
        context = {"alert_thresholds": {
            org.id: AlertThresholds.for_organization(org) for org in organizations
        }}
        serializer = PartSerializer(parts, many=True, context=context)
        return Response({"success": True, "count": parts.count(), "results": serializer.data})

    def post(self, request):
        org = self._resolve_org(request)
        if org is None:
            return Response(
                {"success": False, "message": "Anda belum tergabung dalam bengkel manapun."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        serializer = PartSerializer(data=request.data)
        if serializer.is_valid():
            part = serializer.save(organization=org)
            return Response(
                {"success": True, "part": PartSerializer(part).data},
                status=status.HTTP_201_CREATED,
            )
        return Response({"success": False, "errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

    def _resolve_org(self, request):
        membership = request.user.memberships.filter(is_active=True).first()
        return membership.organization if membership else None


class PartDetailView(TenantScopedAPIView):
    """
    GET/PUT/DELETE /api/parts/<id>/
    PUT deliberately cannot touch current_stock (read_only in the
    serializer) — only name/sku/unit/unit_price/taxonomy fields are
    editable this way. Stock only ever moves through PartUsage or
    StockAdjustment.
    """
    model = Part

    def get(self, request, pk):
        part = self.get_object(pk)
        return Response({"success": True, "part": PartSerializer(part).data})

    def put(self, request, pk):
        part = self.get_object(pk)
        serializer = PartSerializer(part, data=request.data, partial=True)
        if serializer.is_valid():
            part.apply_edit(changed_by=request.user, **serializer.validated_data)
            # 12 Dec 2026 — a part that became a Fluida fits every car.
            fitment.clear_for_fluid(part, changed_by=request.user)
            return Response({"success": True, "part": PartSerializer(part).data})
        return Response({"success": False, "errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

    def delete(self, request, pk):
        part = self.get_object(pk)
        try:
            part.delete()
        except ProtectedError:
            return Response(
                {
                    "success": False,
                    "message": "Part ini sudah pernah digunakan atau memiliki riwayat stok — tidak bisa dihapus.",
                },
                status=status.HTTP_409_CONFLICT,
            )
        return Response({"success": True, "message": "Part berhasil dihapus"})

class PartHistoryView(TenantScopedAPIView):
    """
    GET /api/parts/<id>/history/

    14 Sep 2026 -- real, read-only view onto Part.apply_edit()'s own
    real audit trail. Same shape as CustomerHistoryView/
    VehicleHistoryView (apps.service).
    """
    model = Part

    def get(self, request, pk):
        part = self.get_object(pk)
        changes = part.field_changes.select_related("changed_by")
        return Response({"success": True, "changes": PartFieldChangeSerializer(changes, many=True).data})

class PartUsageListView(TenantScopedAPIView):
    """
    GET/POST /api/service-records/<service_record_id>/part-usages/
    Nested under service record — mirrors ServiceRecordListView's own
    nesting under vehicle, same "this only makes sense in context"
    reasoning.

    The 201 response includes a top-level `warnings` list (empty if
    none) surfaced from the serializer's soft negative-stock check —
    the frontend can display this without it being a hard failure.
    """
    model = PartUsage

    def get(self, request, service_record_id):
        usages = self.get_queryset().filter(service_record_id=service_record_id).select_related("part")
        serializer = PartUsageSerializer(usages, many=True)
        return Response({"success": True, "count": usages.count(), "results": serializer.data})

    def post(self, request, service_record_id):
        service_record = self._get_service_record(request, service_record_id)
        if service_record is None:
            return Response(
                {"success": False, "message": "Catatan servis tidak ditemukan."},
                status=status.HTTP_404_NOT_FOUND,
            )

        # A ServiceRecord that already has an Invoice is frozen — the
        # Invoice already snapshotted whatever PartUsage existed at
        # its own creation time. Letting more usage attach afterward
        # would silently drift real stock and the invoice's own
        # printed numbers apart — exactly the class of bug every
        # snapshot in this codebase (PartUsage.unit_price_at_time,
        # Invoice's customer_name_snapshot, etc.) exists to prevent.
        # This was previously only enforced by the frontend hiding a
        # button — a real gap, since the endpoint itself never
        # checked. getattr() is the correct, idiomatic way to probe a
        # reverse OneToOneField without a try/except: Django's
        # RelatedObjectDoesNotExist is deliberately a subclass of
        # AttributeError specifically so this works.
        if getattr(service_record, "invoice", None) is not None:
            return Response(
                {
                    "success": False,
                    "message": "Catatan servis ini sudah memiliki invoice — tidak bisa menambah part lagi.",
                },
                status=status.HTTP_409_CONFLICT,
            )

        payload = dict(request.data)
        payload["service_record"] = service_record_id
        context = {"request": request}
        serializer = PartUsageSerializer(data=payload, context=context)
        if serializer.is_valid():
            usage = serializer.save()
            return Response(
                {
                    "success": True,
                    "part_usage": PartUsageSerializer(usage).data,
                    "warnings": context.get("warnings", []),
                },
                status=status.HTTP_201_CREATED,
            )
        return Response({"success": False, "errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

    def _get_service_record(self, request, service_record_id):
        # Deliberately not self.get_queryset() — that filters by
        # self.model, which is PartUsage here, not ServiceRecord.
        # Same tenant-scoping logic as TenantScopedAPIView, applied
        # to the actual model this lookup needs — same pattern
        # already used in apps.invoicing.views and apps.workorders.views
        # for the same reason.
        user = request.user
        if user.role == "super_admin":
            qs = ServiceRecord.objects.all()
        else:
            org_ids = user.memberships.filter(is_active=True).values_list("organization_id", flat=True)
            qs = ServiceRecord.objects.filter(organization_id__in=org_ids)
        return qs.filter(pk=service_record_id).first()


class StockAdjustmentListView(TenantScopedAPIView):
    """
    GET/POST /api/parts/<part_id>/adjustments/
    Nested under part — every adjustment only ever makes sense
    against one specific part's running total.
    """
    model = StockAdjustment

    def get(self, request, part_id):
        adjustments = self.get_queryset().filter(part_id=part_id)
        serializer = StockAdjustmentSerializer(adjustments, many=True)
        return Response({"success": True, "count": adjustments.count(), "results": serializer.data})

    def post(self, request, part_id):
        payload = dict(request.data)
        payload["part"] = part_id
        serializer = StockAdjustmentSerializer(data=payload, context={"request": request})
        if serializer.is_valid():
            adjustment = serializer.save(created_by=request.user)
            return Response(
                {"success": True, "adjustment": StockAdjustmentSerializer(adjustment).data},
                status=status.HTTP_201_CREATED,
            )
        return Response({"success": False, "errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

class PartStockSummaryView(TenantScopedAPIView):
    """GET /api/parts/stock-summary/"""
    model = Part

    def get(self, request):
        org = self._resolve_org(request)
        if org is None:
            return Response(
                {"success": False, "message": "Anda belum tergabung dalam bengkel manapun."},
                status=status.HTTP_404_NOT_FOUND,
            )
        data = reports.stock_summary(org)
        return Response({"success": True, **data})

    def _resolve_org(self, request):
        membership = request.user.memberships.filter(is_active=True).first()
        return membership.organization if membership else None


class PartFitmentsView(TenantScopedAPIView):
    """
    PUT /api/parts/<id>/fitments/ — 12 Dec 2026, "Cocok untuk kendaraan".
    Body: {"fitments": [{"brand": "TOYOTA", "model": "Avanza",
    "year_from": 2012, "year_to": 2021}, ...]} — the part's complete new
    list (send [] to clear it). Replaces every row at once; see
    fitment.replace_fitments() for the checks and the history entry.
    400 lists one readable message per problem ("Baris 2: ...").
    """
    model = Part

    def put(self, request, pk):
        part = self.get_object(pk)
        body = request.data if isinstance(request.data, dict) else {}
        try:
            fitment.replace_fitments(part, body.get("fitments", None), changed_by=request.user)
        except DjangoValidationError as exc:
            return Response(
                {"success": False, "errors": {"fitments": exc.messages}},
                status=status.HTTP_400_BAD_REQUEST,
            )
        part = self.get_queryset().prefetch_related("fitments").get(pk=part.pk)
        return Response({"success": True, "part": PartSerializer(part).data})


class PartGroupPricesView(TenantScopedAPIView):
    """
    PUT /api/parts/<id>/group-prices/ — 27 Dec 2026, Golongan Harga. Owner only.
    Body: {"prices": {"<price group id>": 230000, "<another>": null}}; null =
    follow Reguler. See group_prices.py.
    """
    model = Part

    def put(self, request, pk):
        from apps.service.pricing import is_owner
        part = self.get_object(pk)
        if not is_owner(request.user, part.organization_id):
            return Response(
                {"success": False, "message": "Hanya pemilik bengkel yang bisa mengubah harga golongan."},
                status=status.HTTP_403_FORBIDDEN,
            )
        body = request.data if isinstance(request.data, dict) else {}
        try:
            set_group_prices(part, body.get("prices"), changed_by=request.user)
        except ValueError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"success": True, "part": PartSerializer(self.get_object(pk)).data})


class VehicleCatalogView(TenantScopedAPIView):
    """
    GET /api/vehicle-catalog/ — 12 Dec 2026. Every brand with its models
    (the shared list in vehicle_catalog.py plus this shop's own), and the
    production-year range the part form accepts.
    """
    model = Part

    def get(self, request):
        org = self.get_organization()
        if org is None:
            return Response(
                {"success": False, "message": "Anda belum tergabung dalam bengkel manapun."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response({
            "success": True,
            "brands": fitment.catalog_for(org),
            "earliest_year": fitment.EARLIEST_YEAR,
            "latest_year": fitment.latest_year(),
        })


class VehicleCatalogModelView(TenantScopedAPIView):
    """
    POST /api/vehicle-catalog/models/ {"brand": "TOYOTA", "name": "Agya GR"}
    — "+ Model baru" in the part form. 201 when the model was added for
    this shop, 200 when it already existed (returned as it is stored).
    """
    model = Part

    def post(self, request):
        org = self.get_organization()
        if org is None:
            return Response(
                {"success": False, "message": "Anda belum tergabung dalam bengkel manapun."},
                status=status.HTTP_404_NOT_FOUND,
            )
        body = request.data if isinstance(request.data, dict) else {}
        try:
            name, created = fitment.add_shop_model(org, body.get("brand"), body.get("name"))
        except DjangoValidationError as exc:
            return Response({"success": False, "message": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {"success": True, "brand": str(body.get("brand")).strip().upper(), "name": name, "created": created},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class PartRestockAlertsView(TenantScopedAPIView):
    """
    GET /api/parts/restock-alerts/ — 12 Dec 2026, the "Stok Perlu Diisi"
    card on Ringkasan. Every part of the acting shop that needs
    restocking, most urgent first: out of stock, then Mahal, Sedang,
    Cepat Habis, Atur sendiri, then by name. The card shows the first
    few and links to the full list (/api/parts/?low_stock=true, same
    rule, same parts). `thresholds` echoes the shop's tier numbers so
    the card can say "≤ 2" without a second request.
    """
    model = Part

    def get(self, request):
        org = self.get_organization()
        if org is None:
            return Response(
                {"success": False, "message": "Anda belum tergabung dalam bengkel manapun."},
                status=status.HTTP_404_NOT_FOUND,
            )
        thresholds, parts = parts_needing_restock(org)
        prefetch_related_objects(parts, "fitments", "group_prices")   # each part's fitment (12 Dec 2026)
        serializer = PartSerializer(
            parts, many=True, context={"alert_thresholds": {org.id: thresholds}},
        )
        return Response({
            "success": True,
            "count": len(parts),
            "out_of_stock_count": sum(1 for p in parts if p.current_stock <= 0),
            "thresholds": {
                "mahal": f"{thresholds.mahal:.2f}",
                "sedang": f"{thresholds.sedang:.2f}",
                "cepat_habis": f"{thresholds.cepat_habis:.2f}",
            },
            "results": serializer.data,
        })


class PartMovementHistoryView(TenantScopedAPIView):
    """
    GET /api/parts/<part_id>/movements/
    Same tenant-scoped single-object lookup pattern already used by
    PartDetailView.get() — self.get_object() handles the 404 case
    consistently, not reinvented here.
    """
    model = Part

    def get(self, request, part_id):
        part = self.get_object(part_id)
        rows = reports.movement_history(part)
        return Response({"success": True, "movements": rows})


class StockOpnameSessionListView(TenantScopedAPIView):
    """
    GET  /api/stock-opname/  — list sessions for this org
    POST /api/stock-opname/  — start a new session

    POST body: {"part_ids": ["<uuid>", ...]} — the caller-chosen
    scope, e.g. whatever's currently showing in the active reorder-
    cadence tab on the frontend. Chris and Made's own confirmed call
    (Sprint 7, Task 7.3): NOT organization-wide by default.

    Deliberately flat — "stock-opname/", not "inventory/stock-opname/"
    — matching every other route in this app's real urls.py exactly
    (parts/, service-records/.../part-usages/). Confirmed against the
    real file rather than guessed, avoiding a repeat of the Supplier
    Reliability nested-vs-flat mistake this exact file's own comment
    warns about.
    """
    model = StockOpnameSession

    def get(self, request):
        sessions = self.get_queryset().order_by("-created_at")
        serializer = StockOpnameSessionSerializer(sessions, many=True)
        return Response({"success": True, "count": sessions.count(), "results": serializer.data})

    def post(self, request):
        org = self._resolve_org(request)
        if org is None:
            return Response(
                {"success": False, "message": "Anda belum tergabung dalam bengkel manapun."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        part_ids = request.data.get("part_ids") or []
        try:
            session = StockOpnameSession.start_session(
                organization=org, part_ids=part_ids, created_by=request.user,
            )
        except ValueError as exc:
            return Response({"success": False, "message": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            {"success": True, "session": StockOpnameSessionSerializer(session).data},
            status=status.HTTP_201_CREATED,
        )

    def _resolve_org(self, request):
        membership = request.user.memberships.filter(is_active=True).first()
        return membership.organization if membership else None


class StockOpnameSessionDetailView(TenantScopedAPIView):
    """
    GET   /api/stock-opname/<id>/  — full session detail,
          including every line item's system_stock_at_time,
          physical_count, and computed variance.
    PATCH /api/stock-opname/<id>/  — record one or more
          physical counts.

    PATCH body: {"counts": [{"part_id": "<uuid>", "physical_count": 12.5}, ...]}
    Deliberately batch-shaped, not one-line-per-request — the guided
    UI submits every count entered so far in one call, incrementally
    or all at once, staff's choice. Unmentioned lines are left
    untouched. Each count goes through
    StockOpnameLineItem.record_count(), which itself blocks any
    attempt to edit a count after the session is already COMPLETED.
    """
    model = StockOpnameSession

    def get(self, request, pk):
        session = self.get_object(pk)
        return Response({"success": True, "session": StockOpnameSessionSerializer(session).data})

    def patch(self, request, pk):
        session = self.get_object(pk)
        counts = request.data.get("counts") or []
        errors = []
        for entry in counts:
            part_id = entry.get("part_id")
            physical_count = entry.get("physical_count")
            line = session.line_items.filter(part_id=part_id).first()
            if line is None:
                errors.append(f"Part {part_id} tidak ada dalam sesi ini.")
                continue
            try:
                line.record_count(physical_count)
            except ValueError as exc:
                errors.append(str(exc))
        if errors:
            return Response({"success": False, "errors": errors}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"success": True, "session": StockOpnameSessionSerializer(session).data})


class StockOpnameSessionCompleteView(TenantScopedAPIView):
    """
    POST /api/stock-opname/<id>/complete/

    Computes variance for every line, applies real StockAdjustment
    corrections to Part.current_stock, and — only if the netted
    totals aren't both zero — publishes StockOpnameCompleted for the
    accounting engine to post. See StockOpnameSession.complete()'s
    own docstring for the full behavior, including the hard block on
    completing a session with any uncounted line.
    """
    model = StockOpnameSession

    def post(self, request, pk):
        session = self.get_object(pk)
        try:
            session.complete()
        except ValueError as exc:
            return Response({"success": False, "message": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"success": True, "session": StockOpnameSessionSerializer(session).data})
