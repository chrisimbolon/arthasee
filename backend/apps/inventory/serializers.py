# =============================================================================
# === backend/apps/inventory/serializers.py ===
# =============================================================================
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from .models import (Part, PartFieldChange, PartUsage, StockAdjustment,
                     StockOpnameLineItem, StockOpnameSession)
from .fitment import effective_fitments
from .stock_alerts import AlertThresholds, alert_threshold


def _user_org_ids(request):
    """
    Same helper as apps.service.serializers' own copy — kept as a
    small local duplicate rather than a cross-app import. This one
    function is genuinely tiny and app-agnostic; importing it from
    apps.service would create a real dependency in the direction we
    just spent effort removing (inventory should not need to know
    apps.service exists to answer "what orgs can this user see").
    """
    return request.user.memberships.filter(is_active=True).values_list(
        "organization_id", flat=True
    )


class PartSerializer(serializers.ModelSerializer):
    # 12 Dec 2026 — "Stok Perlu Diisi". alert_threshold is the stock level
    # at or below which this part alerts ("2.00"), or null when it never
    # does (Tidak distok). Read-only and worked out by apps/inventory/
    # stock_alerts.py, the one place the rule lives, so the parts list can
    # mark "Habis"/"Menipis" without copying the rule into the frontend.
    # Views that serialize many parts pass context["alert_thresholds"]
    # ({organization_id: AlertThresholds}) to avoid one lookup per part.
    alert_threshold = serializers.SerializerMethodField()
    # 12 Dec 2026 — "Cocok untuk kendaraan": read-only here; written only
    # through PUT /api/parts/<id>/fitments/ (apps/inventory/fitment.py).
    # A part still carrying the old single vehicle_brand shows it as one
    # brand-wide row with legacy=true. Fluids: always [].
    fitments = serializers.SerializerMethodField()
    # 27 Dec 2026 — {price group id: "230000.00"}, only groups with their own
    # price. Read-only: written through PUT /api/parts/<id>/group-prices/.
    group_prices = serializers.SerializerMethodField()

    class Meta:
        model  = Part
        fields = [
            "id", "name", "sku", "unit", "current_stock", "unit_price", "cost_price", "minimum_stock",
            "stock_alert_level", "alert_threshold", "fitments", "group_prices",
            "item_type", "vehicle_brand", "fluid_brand", "viscosity_grade", "reorder_cadence",
            "created_at", "updated_at",
        ]
        # current_stock is intentionally NOT writable here — it only
        # ever changes through PartUsage or StockAdjustment, both of
        # which go through the atomic F() update in models.py.
        # cost_price is ALSO read-only — real ledger-consistency fix,
        # 24 Aug 2026: this field is exclusively system-maintained by
        # GoodsReceivedNoteLineItem.save()'s own "Last Cost" logic. A
        # manually-entered value here would immediately drift from
        # the real GRN history this field exists to reflect, and
        # would silently break the whole point of the fix (GL
        # consistency between GoodsReceived's debit and PartConsumed's
        # credit on Account 1301). unit_price, unlike current_stock
        # and cost_price, IS writable — a value a shop owner sets and
        # adjusts directly, not derived from stock movement.
        # minimum_stock and the Sprint 7 taxonomy fields are also
        # writable, same treatment as unit_price.
        read_only_fields = ["id", "current_stock", "cost_price", "created_at", "updated_at"]

    def get_alert_threshold(self, part):
        cache = self.context.setdefault("alert_thresholds", {})
        thresholds = cache.get(part.organization_id)
        if thresholds is None:
            thresholds = AlertThresholds.for_organization(part.organization)
            cache[part.organization_id] = thresholds
        value = alert_threshold(part, thresholds)
        return None if value is None else f"{value:.2f}"

    def get_fitments(self, part):
        return effective_fitments(part)

    def get_group_prices(self, part):
        return {str(row.price_group_id): str(row.price) for row in part.group_prices.all()}

    def validate_minimum_stock(self, value):
        # 12 Dec 2026 — a negative "Stok Min" never meant anything; the
        # alert rule already treats it as 0, so refuse it at the door.
        if value is not None and value < 0:
            raise serializers.ValidationError("Stok minimum tidak boleh negatif.")
        return value

    def validate(self, data):
        """
        Sprint 7, Task 7.1 — enforces the SPARE_PART/FLUID mutual-
        exclusivity invariant. DRF's ModelSerializer does NOT call
        Model.full_clean()/clean() automatically, so this explicitly
        builds a transient, correctly-merged Part (existing instance
        fields overridden by whatever's actually changing in this
        request) and calls its real Part.clean() — the single source
        of truth for this rule, per Chris's own confirmed call, not a
        second copy of the same logic living here.
        """
        taxonomy_fields = ("item_type", "vehicle_brand", "fluid_brand", "viscosity_grade")
        merged = {
            field: data.get(field, getattr(self.instance, field, None) if self.instance else None)
            for field in taxonomy_fields
        }
        # item_type always has a real default even on a brand-new,
        # not-yet-saved instance — Part.ItemType.SPARE_PART matches
        # the model field's own default.
        if merged["item_type"] is None:
            merged["item_type"] = Part.ItemType.SPARE_PART
        for field in ("vehicle_brand", "fluid_brand", "viscosity_grade"):
            if merged[field] is None:
                merged[field] = ""

        temp = Part(**merged)
        try:
            temp.clean()
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict)
        return data

class PartFieldChangeSerializer(serializers.ModelSerializer):
    """
    14 Sep 2026 — real, read-only serializer for the "Riwayat
    Perubahan" modal on the inventory page. Identical shape to
    CustomerFieldChangeSerializer/VehicleFieldChangeSerializer
    (apps.service) — deliberately not shared/reused as one generic
    serializer, since these are genuinely separate models with no
    real relationship, only a coincidentally identical field set.
    """
    changed_by_name = serializers.CharField(source="changed_by.full_name", read_only=True, default=None)

    class Meta:
        model  = PartFieldChange
        fields = ["id", "field_name", "field_label", "old_value", "new_value", "changed_by_name", "changed_at"]
        read_only_fields = fields

class PartUsageSerializer(serializers.ModelSerializer):
    part_name = serializers.CharField(source="part.name", read_only=True)
    unit      = serializers.CharField(source="part.unit", read_only=True)
    resulting_stock = serializers.SerializerMethodField()

    class Meta:
        model  = PartUsage
        fields = [
            "id", "service_record", "part", "part_name", "unit",
            "quantity", "unit_price_at_time", "resulting_stock", "created_at",
        ]
        read_only_fields = ["id", "part_name", "unit", "unit_price_at_time", "resulting_stock", "created_at"]

    def get_resulting_stock(self, obj):
        return obj.part.current_stock

    def validate(self, data):
        """
        Deliberately a WARNING, not a hard block — see the module
        docstring in models.py for the real-world reasoning.
        """
        part = data.get("part") or getattr(self.instance, "part", None)
        quantity = data.get("quantity")
        if part and quantity is not None and part.current_stock < quantity:
            self.context.setdefault("warnings", []).append(
                f"Stok '{part.name}' akan menjadi negatif "
                f"({part.current_stock} - {quantity} = {part.current_stock - quantity})."
            )
        return data

    def validate_part(self, part):
        request = self.context.get("request")
        if request is None or request.user.role == "super_admin":
            return part
        if part.organization_id not in _user_org_ids(request):
            raise serializers.ValidationError("Part tidak ditemukan.")
        return part

    def validate_service_record(self, service_record):
        request = self.context.get("request")
        if request is None or request.user.role == "super_admin":
            return service_record
        if service_record.organization_id not in _user_org_ids(request):
            raise serializers.ValidationError("Catatan servis tidak ditemukan.")
        return service_record


class StockAdjustmentSerializer(serializers.ModelSerializer):
    part_name = serializers.CharField(source="part.name", read_only=True)
    created_by_name = serializers.CharField(source="created_by.full_name", read_only=True, default=None)
    resulting_stock = serializers.SerializerMethodField()

    class Meta:
        model  = StockAdjustment
        fields = [
            "id", "part", "part_name", "quantity_change", "reason", "notes",
            "created_by", "created_by_name", "resulting_stock", "created_at",
        ]
        read_only_fields = ["id", "part_name", "created_by", "created_by_name", "resulting_stock", "created_at"]

    def get_resulting_stock(self, obj):
        return obj.part.current_stock

    def validate_part(self, part):
        request = self.context.get("request")
        if request is None or request.user.role == "super_admin":
            return part
        if part.organization_id not in _user_org_ids(request):
            raise serializers.ValidationError("Part tidak ditemukan.")
        return part


class StockOpnameLineItemSerializer(serializers.ModelSerializer):
    """
    Sprint 7, Task 7.3. `variance` is a real computed property
    (physical_count - system_stock_at_time), null until a count is
    actually recorded — never defaulted to 0, matching the model's
    own "genuinely uncounted, not zero" distinction.
    """
    part_name = serializers.CharField(source="part.name", read_only=True)
    unit      = serializers.CharField(source="part.unit", read_only=True)
    variance  = serializers.SerializerMethodField()

    class Meta:
        model  = StockOpnameLineItem
        fields = [
            "id", "part", "part_name", "unit",
            "system_stock_at_time", "physical_count", "variance",
        ]
        # physical_count is writable ONLY through
        # StockOpnameLineItem.record_count() — called from the
        # session's own PATCH view, never directly through this
        # serializer, so it's read-only here (the view mutates the
        # model instance, then re-serializes for the response).
        read_only_fields = ["id", "part_name", "unit", "system_stock_at_time", "physical_count", "variance"]

    def get_variance(self, obj):
        return obj.variance


class StockOpnameSessionSerializer(serializers.ModelSerializer):
    """
    Sprint 7, Task 7.3. Entirely read-only from this serializer's own
    point of view — sessions are only ever created via
    StockOpnameSession.start_session() and completed via .complete(),
    both real model methods with their own validation, never via a
    generic serializer.save().
    """
    line_items = StockOpnameLineItemSerializer(many=True, read_only=True)
    created_by_name = serializers.CharField(source="created_by.full_name", read_only=True, default=None)

    class Meta:
        model  = StockOpnameSession
        fields = [
            "id", "number", "status", "completed_at",
            "created_by", "created_by_name", "line_items", "created_at", "updated_at",
        ]
        read_only_fields = fields
