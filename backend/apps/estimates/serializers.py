# =============================================================================
# === backend/apps/estimates/serializers.py ===
# =============================================================================
from decimal import Decimal

from apps.service.pricing import REGULAR_NAME, is_owner
from rest_framework import serializers

from .models import Estimate, EstimateLineItem


def _user_org_ids(request):
    return request.user.memberships.filter(is_active=True).values_list(
        "organization_id", flat=True
    )


def _format_km(value):
    """Plain Indonesian thousands-separator formatting — same
    convention as money() on the frontend and _format_rupiah in
    apps.contracts.exports, just without a currency prefix."""
    return f"{value:,}".replace(",", ".")


class EstimateLineItemSerializer(serializers.ModelSerializer):
    part_name = serializers.CharField(source="part.name", read_only=True, default=None)
    subtotal  = serializers.DecimalField(max_digits=14, decimal_places=2, read_only=True)

    class Meta:
        model  = EstimateLineItem
        fields = ["id", "estimate", "kind", "description", "quantity", "unit_price", "part", "part_name", "service_item",
                  "list_price", "regular_price", "subtotal", "created_at"]
        read_only_fields = ["id", "part_name", "list_price", "regular_price", "subtotal", "created_at"]

    def validate_part(self, part):
        if part is None:
            return part
        request = self.context.get("request")
        if request is None or request.user.role == "super_admin":
            return part
        if part.organization_id not in _user_org_ids(request):
            raise serializers.ValidationError("Part tidak ditemukan.")
        return part

    def validate_service_item(self, service_item):
        # 21 Oct 2026 (Phase 21, Task 21.4) — same tenant check as part above.
        if service_item is None:
            return service_item
        request = self.context.get("request")
        if request is None or request.user.role == "super_admin":
            return service_item
        if service_item.organization_id not in _user_org_ids(request):
            raise serializers.ValidationError("Jasa tidak ditemukan di Daftar Jasa.")
        return service_item

    def validate(self, attrs):
        if attrs.get("service_item") is not None and attrs.get("kind") != "labor":
            raise serializers.ValidationError({"service_item": "Hanya baris Jasa yang bisa diambil dari Daftar Jasa."})
        return attrs


def detail_payload(estimate, request):
    """
    One estimate as the Estimate page needs it: the serializer plus what is
    too expensive for a list, or only for the owner (27 Dec 2026).
    """
    data = dict(EstimateSerializer(estimate).data)

    data["price_change"] = None
    if estimate.price_group_changed():
        current = estimate.current_price_group()
        shown = estimate.organization.show_price_group
        data["price_change"] = {
            "from": data["price_group_name"],
            "to": (current.name if current else REGULAR_NAME) if shown else None,
            "total": f"{estimate.total_after_refresh():.2f}",
        }

    # Pak Made: only the owner sees the profit. Parts without a cost yet (never
    # received through a GRN) are counted, not guessed.
    data["parts_profit"] = None
    if is_owner(request.user, estimate.organization_id):
        parts = [li for li in estimate.line_items.select_related("part") if li.part_id]
        known = [li for li in parts if li.part.cost_price > 0]
        if parts:
            profit = sum((li.quantity * (li.unit_price - li.part.cost_price) for li in known), Decimal("0"))
            data["parts_profit"] = {"amount": f"{profit:.2f}", "without_cost": len(parts) - len(known)}
    return data


class EstimateSerializer(serializers.ModelSerializer):
    line_items      = EstimateLineItemSerializer(many=True, read_only=True)
    vehicle_plate    = serializers.CharField(source="vehicle.plate_number", read_only=True)
    customer_name    = serializers.CharField(source="vehicle.customer.name", read_only=True)
    created_by_name  = serializers.CharField(source="created_by.full_name", read_only=True, default=None)
    total            = serializers.SerializerMethodField()
    # Read-only, pulled directly from Vehicle.last_service_odometer_km
    # — already a real, correctly-maintained field (kept in sync on
    # every ServiceRecord.save()), not something this app needs to
    # compute itself. Chris's own spec: "KM Terakhir Service" comes
    # specifically from the vehicle's last completed service record,
    # which is exactly what this field already represents.
    last_service_odometer_km = serializers.IntegerField(
        source="vehicle.last_service_odometer_km", read_only=True, default=None,
    )
    # 27 Dec 2026 — Golongan Harga. The name is what the page shows: null when
    # the shop switched it off in Pengaturan.
    price_group_name = serializers.SerializerMethodField()

    class Meta:
        model  = Estimate
        fields = [
            "id", "vehicle", "vehicle_plate", "customer_name",
            "number", "sequence_number", "status",
            "diagnosis_notes", "odometer_km_intake", "last_service_odometer_km",
            "rejection_reason", "rejection_notes",
            "work_order", "line_items", "total", "price_group", "price_group_name",
            "created_by", "created_by_name", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "vehicle_plate", "customer_name", "number", "sequence_number", "status",
            "last_service_odometer_km",
            "rejection_reason", "rejection_notes",
            "work_order", "line_items", "total", "price_group", "price_group_name",
            "created_by", "created_by_name", "created_at", "updated_at",
        ]

    def get_price_group_name(self, obj):
        if not obj.organization.show_price_group:
            return None
        return obj.price_group.name if obj.price_group else REGULAR_NAME

    def get_total(self, obj):
        return sum((li.subtotal for li in obj.line_items.all()), Decimal("0"))

    def validate_vehicle(self, vehicle):
        request = self.context.get("request")
        if request is None or request.user.role == "super_admin":
            return vehicle
        if vehicle.organization_id not in _user_org_ids(request):
            raise serializers.ValidationError("Kendaraan tidak ditemukan.")
        return vehicle

    def validate_odometer_km_intake(self, value):
        """
        Chris's explicit call, 31 Jul: hard block, not a soft warning
        — cannot save if less than the vehicle's last recorded
        service odometer. self.instance is available here because
        this field is only ever written through an update (PUT) on
        an existing Estimate, never at creation — there's always a
        real vehicle to check against by the time this runs.
        """
        if value is None:
            return value
        vehicle = self.instance.vehicle if self.instance else None
        if vehicle is None:
            return value
        last_km = vehicle.last_service_odometer_km
        if last_km is not None and value < last_km:
            raise serializers.ValidationError(
                f"KM saat masuk ({_format_km(value)}) tidak boleh kurang dari "
                f"KM service terakhir ({_format_km(last_km)})."
            )
        return value
