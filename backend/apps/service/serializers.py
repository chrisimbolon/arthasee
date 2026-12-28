# =============================================================================
# === backend/apps/service/serializers.py ===
# =============================================================================
from decimal import Decimal

from apps.inventory.fitment import latest_year, resolve_vehicle_model
from apps.inventory.vehicle_catalog import BRANDS, EARLIEST_YEAR, brand_label
from rest_framework import serializers

from .models import (VEHICLE_CLASSES, Customer, CustomerFieldChange,
                     PriceGroup, ServiceItem, ServiceItemChange, ServiceRecord, Vehicle,
                     VehicleFieldChange, normalise_vehicle_class)


def _user_org_ids(request):
    return request.user.memberships.filter(is_active=True).values_list(
        "organization_id", flat=True
    )


class CustomerSerializer(serializers.ModelSerializer):
    vehicle_count = serializers.IntegerField(source="vehicles.count", read_only=True)
    # 27 Dec 2026 — Golongan Harga; null = Reguler. Who may set it, and which
    # groups fit which customer: pricing.clean_customer_group(). A write needs
    # context: "request", and "organization" when the customer is new.
    price_group = serializers.PrimaryKeyRelatedField(
        queryset=PriceGroup.objects.all(), allow_null=True, required=False,
    )
    price_group_name = serializers.CharField(source="price_group.name", read_only=True, default=None)

    class Meta:
        model  = Customer
        # email added 12 Dec 2026 (Tambah Pelanggan asks for it; service
        # reminders and the customer portal already use it, and
        # Customer.apply_edit() already tracks it).
        fields = ["id", "name", "phone", "email", "stnk_name", "customer_type",
                  "price_group", "price_group_name", "vehicle_count", "created_at", "updated_at"]
        # customer_type deliberately editable, not read-only — unlike
        # vehicle_count (a derived count) or created_at, this is a
        # real classification the person creating the Customer should
        # set explicitly. Defaults to INDIVIDUAL server-side (see the
        # model), so omitting it entirely from a create payload still
        # behaves correctly — it's optional, not read-only.
        read_only_fields = ["id", "vehicle_count", "created_at", "updated_at"]

    def validate(self, attrs):
        from .pricing import clean_customer_group

        current = self.instance.price_group if self.instance else None
        asked = attrs.get("price_group", current)
        if asked is None and current is None:
            return attrs
        request = self.context.get("request")
        organization = self.instance.organization if self.instance else self.context.get("organization")
        try:
            attrs["price_group"] = clean_customer_group(
                organization_id=organization.pk if organization else None,
                user=request.user if request else None,
                customer_type=attrs.get(
                    "customer_type", self.instance.customer_type if self.instance else "INDIVIDUAL",
                ),
                current=current, group=asked,
            )
        except ValueError as e:
            raise serializers.ValidationError({"price_group": [str(e)]})
        return attrs

class CustomerFieldChangeSerializer(serializers.ModelSerializer):
    """
    13 Sep 2026 — real, read-only serializer for the "Riwayat" tab.
    Every field read-only — this is a real, immutable audit trail,
    never something a client is meant to write to directly (writes
    only ever happen implicitly, via Customer.apply_edit()).
    """
    changed_by_name = serializers.CharField(source="changed_by.full_name", read_only=True, default=None)

    class Meta:
        model  = CustomerFieldChange
        fields = ["id", "field_name", "field_label", "old_value", "new_value", "changed_by_name", "changed_at"]
        read_only_fields = fields

class VehicleFieldChangeSerializer(serializers.ModelSerializer):
    """
    14 Sep 2026 — real, read-only serializer for the "Riwayat
    Perubahan" section on vehicle-detail. Identical shape to
    CustomerFieldChangeSerializer — deliberately not shared/reused as
    one generic serializer, since VehicleFieldChange and
    CustomerFieldChange are genuinely separate models with no real
    relationship, only a coincidentally identical field set.
    """
    changed_by_name = serializers.CharField(source="changed_by.full_name", read_only=True, default=None)

    class Meta:
        model  = VehicleFieldChange
        fields = ["id", "field_name", "field_label", "old_value", "new_value", "changed_by_name", "changed_at"]
        read_only_fields = fields

class ServiceRecordSerializer(serializers.ModelSerializer):
    created_by_name = serializers.CharField(source="created_by.full_name", read_only=True, default=None)
    part_usages      = serializers.SerializerMethodField()
    invoice_id        = serializers.SerializerMethodField()
    # Sansan's mockup for the Vehicle Timeline shows a real cost per
    # entry — the actual invoice total, not just whether one exists
    # (invoice_id) or what was originally quoted
    # (original_estimate_total). Same getattr-on-reverse-OneToOne
    # pattern as everything else on this serializer; Invoice.total
    # is itself already a computed property (summed from line items,
    # never stored), so this is read-only all the way down.
    invoice_total      = serializers.SerializerMethodField()
    original_estimate_total = serializers.SerializerMethodField()
    # 3 Sep 2026 — real UX gap found live: once a WorkOrder progresses
    # (or an Estimate's quotation needs re-checking against what was
    # actually charged), there was no way back to the original
    # Estimate document from the Riwayat Servis timeline — only its
    # TOTAL was ever surfaced (original_estimate_total above), never
    # its ID/number to actually link to. Same getattr-on-reverse-
    # OneToOne traversal that field already proves out
    # (ServiceRecord -> WorkOrder -> Estimate, entirely via reverse
    # accessors) — this is the exact same chain, just returning the
    # estimate's own identity instead of a computed sum. No schema
    # change: Estimate.work_order (a real OneToOneField, related_name
    # "estimate") already makes this reverse link free.
    estimate_id     = serializers.SerializerMethodField()
    estimate_number = serializers.SerializerMethodField()
    # Sansan's "two disconnected sections" review, resolved: rather
    # than merging WorkOrder/ServiceRecord into one data model (which
    # was explicitly ruled out — see PROJECT_STATE, "existing
    # ServiceRecord/Invoice history preserved exactly as-is, work
    # order is additive"), the fix is a read-only reverse link so the
    # frontend can render a completed WorkOrder as one linked entry
    # instead of two unrelated cards. Same getattr-on-reverse-
    # OneToOne pattern already proven by get_invoice_id and
    # get_original_estimate_total just below — no new coupling risk,
    # this app still imports nothing from apps.workorders.
    work_order_id     = serializers.SerializerMethodField()
    work_order_number = serializers.SerializerMethodField()

    class Meta:
        model  = ServiceRecord
        fields = [
            "id", "vehicle", "service_date", "odometer_km",
            "issue_description", "parts_replaced", "notes", "part_usages",
            "invoice_id", "invoice_total", "original_estimate_total",
            "estimate_id", "estimate_number",
            "work_order_id", "work_order_number",
            "created_by", "created_by_name", "created_at",
        ]
        read_only_fields = [
            "id", "created_by", "created_by_name", "created_at",
            "part_usages", "invoice_id", "invoice_total", "original_estimate_total",
            "estimate_id", "estimate_number",
            "work_order_id", "work_order_number",
        ]

    def get_part_usages(self, obj):
        return [
            {
                "id": pu.id, "part": pu.part_id, "part_name": pu.part.name,
                "quantity": pu.quantity, "unit": pu.part.unit,
                "unit_price_at_time": pu.unit_price_at_time,
            }
            for pu in obj.part_usages.select_related("part").all()
        ]

    def _get_estimate(self, obj):
        # Shared traversal — same reverse-accessor chain
        # get_original_estimate_total already established, factored
        # out so estimate_id/estimate_number don't each re-walk it
        # independently. getattr with a default is the correct way
        # to probe each reverse OneToOne: Django's
        # RelatedObjectDoesNotExist is deliberately a subclass of
        # AttributeError specifically so this works, for a record
        # that never went through a Work Order at all, or one that
        # did but was never quoted first (both entirely normal).
        work_order = getattr(obj, "work_order", None)
        if work_order is None:
            return None
        return getattr(work_order, "estimate", None)

    def get_original_estimate_total(self, obj):
        estimate = self._get_estimate(obj)
        if estimate is None:
            return None
        return sum((li.subtotal for li in estimate.line_items.all()), Decimal("0"))

    def get_estimate_id(self, obj):
        estimate = self._get_estimate(obj)
        return estimate.id if estimate else None

    def get_estimate_number(self, obj):
        # Split into its own field rather than overloading
        # estimate_id's presence — same reasoning as work_order_number
        # existing purely so the frontend gets the human-readable
        # number ("EST #33") for display without a second lookup.
        estimate = self._get_estimate(obj)
        return estimate.number if estimate else None

    def get_invoice_id(self, obj):
        # apps.invoicing.Invoice's OneToOneField reverse accessor —
        # getattr with a default is the correct, idiomatic way to
        # check a reverse OneToOne without a try/except: Django's
        # RelatedObjectDoesNotExist is deliberately a subclass of
        # both the target model's DoesNotExist AND AttributeError,
        # specifically so getattr(obj, 'invoice', None) works.
        invoice = getattr(obj, "invoice", None)
        return invoice.id if invoice else None

    def get_invoice_total(self, obj):
        invoice = getattr(obj, "invoice", None)
        return str(invoice.total) if invoice else None

    def get_work_order_id(self, obj):
        # Deliberately null for records created before WorkOrder
        # existed, or any future path that creates a ServiceRecord
        # without going through one — this field only ever surfaces
        # a genuine link, never fabricates one. A CANCELLED WorkOrder
        # never reaches this at all: WorkOrder.cancel() never sets
        # service_record, only close() does, so cancelled orders
        # correctly have no ServiceRecord to be found from.
        work_order = getattr(obj, "work_order", None)
        return work_order.id if work_order else None

    def get_work_order_number(self, obj):
        # Split into its own field rather than overloading
        # work_order_id's presence — the frontend wants the human
        # number ("WO #12") for display without a second lookup, same
        # reasoning as invoice_id existing purely to drive a UI
        # branch cheaply.
        work_order = getattr(obj, "work_order", None)
        return work_order.number if work_order else None

    def validate_vehicle(self, vehicle):
        request = self.context.get("request")
        if request is None or request.user.role == "super_admin":
            return vehicle
        if vehicle.organization_id not in _user_org_ids(request):
            raise serializers.ValidationError("Kendaraan tidak ditemukan.")
        return vehicle


class VehicleSerializer(serializers.ModelSerializer):
    """
    12 Dec 2026 — Merek + Model come from the vehicle list (the same one
    part fitment uses: apps/inventory/vehicle_catalog.py plus the shop's
    own models). `model` is read-only now: the display name, built by
    Vehicle.save() from brand + model_name.

      * create: brand and model_name are required — no free text;
      * edit: sending either one checks both (the other taken from the
        vehicle); an edit that sends neither (KM, colour...) leaves an
        old free-text vehicle exactly as it is.

    vehicle_type defaults to "Mobil" when not sent: the form no longer
    asks, since the vehicle list is cars.
    """
    customer_name              = serializers.CharField(source="customer.name", read_only=True)
    brand_label                = serializers.SerializerMethodField()
    vehicle_type               = serializers.CharField(max_length=100, required=False, default="Mobil")
    is_due_for_service          = serializers.BooleanField(read_only=True)
    is_registration_expiring_soon = serializers.BooleanField(read_only=True)
    service_records             = ServiceRecordSerializer(many=True, read_only=True)

    class Meta:
        model  = Vehicle
        fields = [
            "id", "customer", "customer_name",
            "plate_number", "manufacture_year", "vehicle_type", "body_style", "model",
            "brand", "brand_label", "model_name",
            "chassis_number", "engine_number", "bpkb_number", "color", "registration_expiry",
            "current_odometer_km", "last_service_date", "last_service_odometer_km",
            "is_due_for_service", "is_registration_expiring_soon", "service_records",
            "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "customer_name", "model", "brand_label", "last_service_date", "last_service_odometer_km",
            "is_due_for_service", "is_registration_expiring_soon", "service_records",
            "created_at", "updated_at",
        ]

    def get_brand_label(self, vehicle):
        return brand_label(vehicle.brand) if vehicle.brand else ""

    def validate_plate_number(self, value):
        # 12 Dec 2026 — one spelling per plate: "bp  2344as " stays as typed
        # apart from case and spaces -> "BP 2344AS".
        return " ".join(str(value or "").split()).upper()

    def validate_manufacture_year(self, value):
        """
        28 Dec 2026 — 1950 to next year, the same limits as part fitment.
        A year sent back unchanged always passes: a customer who registers
        online gets a vehicle with year 0 ("not known yet"), and editing its
        colour must not fail because of it.
        """
        if self.instance is not None and value == self.instance.manufacture_year:
            return value
        if not EARLIEST_YEAR <= value <= latest_year():
            raise serializers.ValidationError(f"Tahun antara {EARLIEST_YEAR} dan {latest_year()}.")
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        creating = self.instance is None
        organization = attrs["customer"].organization if creating else self.instance.organization

        # 12 Dec 2026 — a plate already registered in this shop is a clear
        # 400, not the database's unique (organization, plate_number) error.
        plate = attrs.get("plate_number")
        if plate:
            taken = Vehicle.objects.filter(organization=organization, plate_number__iexact=plate)
            if not creating:
                taken = taken.exclude(pk=self.instance.pk)
            if taken.exists():
                raise serializers.ValidationError({"plate_number": f"Nomor plat {plate} sudah terdaftar di bengkel ini."})

        if not creating and "brand" not in attrs and "model_name" not in attrs:
            return attrs   # an edit that leaves Merek/Model alone

        brand = str(attrs.get("brand", "" if creating else self.instance.brand) or "").strip().upper()
        model_name = attrs.get("model_name", "" if creating else self.instance.model_name)
        errors = {}
        if brand not in BRANDS:
            errors["brand"] = "Pilih merek kendaraan."
        elif not str(model_name or "").strip():
            errors["model_name"] = "Pilih model kendaraan."
        else:
            stored = resolve_vehicle_model(organization, brand, model_name)
            if stored is None:
                errors["model_name"] = (
                    f"Model “{str(model_name).strip()}” belum ada di daftar {brand_label(brand)} — "
                    f"tambahkan dulu lewat “+ Model baru”."
                )
            else:
                model_name = stored
        if errors:
            raise serializers.ValidationError(errors)
        attrs["brand"] = brand
        attrs["model_name"] = model_name
        return attrs

    def validate_customer(self, customer):
        request = self.context.get("request")
        if request is None or request.user.role == "super_admin":
            return customer
        if customer.organization_id not in _user_org_ids(request):
            raise serializers.ValidationError("Pelanggan tidak ditemukan.")
        return customer

    def validate_body_style(self, value):
        """
        20 Oct 2026 (Phase 21, Task 21.3) — body_style is now the vehicle's
        price class for Daftar Jasa, so it must be one of VEHICLE_CLASSES
        (or blank). Spelling is normalised ("suv" -> "SUV").

        Old free-text values already in production ("Compact", "edan" —
        19 Oct audit) are tolerated ONLY when sent back unchanged, so
        editing such a vehicle's colour or KM never fails because of its
        old class. Picking a class from the dropdown replaces it.
        """
        value = (value or "").strip()
        if not value:
            return ""
        canonical = normalise_vehicle_class(value)
        if canonical:
            return canonical
        if self.instance is not None and value == self.instance.body_style:
            return value
        raise serializers.ValidationError(
            f"Pilih salah satu kelas: {', '.join(VEHICLE_CLASSES)} — atau kosongkan."
        )


class DirectoryVehicleSerializer(serializers.ModelSerializer):
    """12 Dec 2026 — one car row of Pelanggan & Kendaraan (read-only, light)."""
    brand_label                   = serializers.SerializerMethodField()
    is_due_for_service            = serializers.BooleanField(read_only=True)
    is_registration_expiring_soon = serializers.BooleanField(read_only=True)

    class Meta:
        model  = Vehicle
        fields = [
            "id", "plate_number", "brand", "brand_label", "model_name", "model",
            "manufacture_year", "body_style", "current_odometer_km",
            "last_service_date", "registration_expiry",
            "is_due_for_service", "is_registration_expiring_soon",
        ]
        read_only_fields = fields

    def get_brand_label(self, vehicle):
        return brand_label(vehicle.brand) if vehicle.brand else ""


class DirectoryCustomerSerializer(serializers.ModelSerializer):
    """
    12 Dec 2026 — one customer of Pelanggan & Kendaraan with every car they
    own. Expects vehicles prefetched (CustomerDirectoryView does).
    """
    vehicles = DirectoryVehicleSerializer(many=True, read_only=True)

    class Meta:
        model  = Customer
        fields = ["id", "name", "phone", "email", "stnk_name", "customer_type", "vehicles"]
        read_only_fields = fields


class VehicleListSerializer(VehicleSerializer):
    class Meta(VehicleSerializer.Meta):
        fields = [f for f in VehicleSerializer.Meta.fields if f != "service_records"]


# ── Daftar Jasa — Phase 21, Task 21.3 (20 Oct 2026) ─────────────────────
# Read-only shapes. Writes go through ServiceItem.record()/apply_edit()
# in ServiceItemListView/ServiceItemDetailView, never through a serializer
# save(), so the change history can't be skipped.
class ServiceItemSerializer(serializers.ModelSerializer):
    # {"SUV": "400000.00", ...} — only classes that have their own price.
    class_prices = serializers.SerializerMethodField()
    # 21 Oct 2026 (Phase 21, Task 21.4) — filled only when the list was
    # asked for one vehicle (?vehicle=<id>, passed in as context["vehicle"]):
    # this jasa's price for that vehicle, and whether it is the vehicle
    # class's own price ("class") or the default ("default"). Null otherwise.
    price_for_vehicle = serializers.SerializerMethodField()
    price_source      = serializers.SerializerMethodField()

    class Meta:
        model  = ServiceItem
        fields = [
            "id", "name", "default_price", "is_active", "class_prices",
            "price_for_vehicle", "price_source", "created_at", "updated_at",
        ]
        read_only_fields = fields

    def get_class_prices(self, obj):
        return {row.body_style: str(row.price) for row in obj.class_prices.all()}

    def _vehicle_price(self, obj):
        vehicle = self.context.get("vehicle")
        if vehicle is None:
            return None
        # 27 Dec 2026 — context["price_group"]: that group's price (Golongan Harga).
        from .pricing import labor_price
        price, source = obj.price_for(vehicle)
        return labor_price(price, self.context.get("price_group")), source

    def get_price_for_vehicle(self, obj):
        result = self._vehicle_price(obj)
        return None if result is None else str(result[0])

    def get_price_source(self, obj):
        result = self._vehicle_price(obj)
        return None if result is None else result[1]


class ServiceItemChangeSerializer(serializers.ModelSerializer):
    changed_by_name = serializers.CharField(source="changed_by.full_name", read_only=True, default=None)

    class Meta:
        model  = ServiceItemChange
        fields = ["id", "field_label", "old_value", "new_value", "changed_by_name", "changed_at"]
        read_only_fields = fields
