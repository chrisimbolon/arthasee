# =============================================================================
# === backend/apps/workorders/serializers.py ===
# =============================================================================
from rest_framework import serializers

from .models import (Mechanic, WorkOrder, WorkOrderJobLine,
                     WorkOrderMaterialLine, WorkOrderStage)
from .text import strip_price_suffix


def _user_org_ids(request):
    return request.user.memberships.filter(is_active=True).values_list(
        "organization_id", flat=True
    )


class MechanicSerializer(serializers.ModelSerializer):
    class Meta:
        model  = Mechanic
        # monthly_target, 29 Aug 2026 — deliberately writable, not
        # read-only: Chris's own confirmed reasoning for a real,
        # per-mechanic field was specifically so Made can adjust it
        # per mechanic later without a code change. Same PUT
        # mechanism is_active already uses on the Mekanik page.
        fields = ["id", "name", "is_active", "monthly_target", "created_at", "login"]
        read_only_fields = ["id", "created_at"]

    # 13 Dec 2026 — the mechanic's phone + PIN login, if one was ever
    # set up (null otherwise). Read-only here: it's managed through its
    # own endpoints (mechanics/<id>/login/), never by PUTting a mechanic.
    # Never includes anything about the PIN except when it was sent.
    login = serializers.SerializerMethodField()

    def get_login(self, mechanic):
        from .mechanic_accounts import format_login_phone
        from .models import MechanicAccount

        try:
            account = mechanic.login_account
        except MechanicAccount.DoesNotExist:
            return None
        return {
            "phone":         account.phone,
            "phone_display": format_login_phone(account.phone),
            "email":         account.email,
            "is_active":     account.is_active,
            "is_locked":     account.is_active and account.is_locked(),
            "locked_until":  account.locked_until if account.is_locked() else None,
            "last_login_at": account.last_login_at,
            "pin_sent_at":   account.pin_sent_at,
        }


class MechanicLoginInputSerializer(serializers.Serializer):
    """POST /api/mechanics/<id>/login/ — the phone and email to use."""
    phone = serializers.CharField(max_length=40)
    email = serializers.EmailField()


class WorkOrderJobLineSerializer(serializers.ModelSerializer):
    is_locked = serializers.BooleanField(read_only=True)
    # Declared explicitly, same as is_locked above — is_done is now a
    # read-only Python property (Option B, 4 Aug: completed_at is the
    # only real stored fact), not a model field. ModelSerializer can
    # often auto-detect a property, but explicit beats implicit here,
    # especially right next to another property field already handled
    # this exact way.
    is_done   = serializers.BooleanField(read_only=True)

    class Meta:
        model  = WorkOrderJobLine
        fields = ["id", "work_order", "stage", "description", "service_item", "is_done", "started_at", "completed_at", "is_locked", "created_at"]
        read_only_fields = ["id", "is_done", "started_at", "completed_at", "is_locked", "created_at"]

    def to_representation(self, instance):
        # 16 Oct 2026 (Phase 21, Task 21.1) -- Made's rule, 12 Sep note:
        # "Di WO tidak boleh muncul harga!" WorkOrders approved from an
        # Estimate before this date carry "(estimasi Rp ...)" inside the
        # stored description. Stripped on the way out, never rewritten in
        # the database -- the same regex the job ticket PDF already uses.
        data = super().to_representation(instance)
        if data.get("description"):
            data["description"] = strip_price_suffix(data["description"])
        return data

    def validate_service_item(self, service_item):
        # 21 Oct 2026 (Phase 21, Task 21.4) -- a jasa from another shop's
        # Daftar Jasa is "not found", same as every other tenant check here.
        if service_item is None:
            return service_item
        request = self.context.get("request")
        if request is None or request.user.role == "super_admin":
            return service_item
        if service_item.organization_id not in _user_org_ids(request):
            raise serializers.ValidationError("Jasa tidak ditemukan di Daftar Jasa.")
        return service_item

    def validate_stage(self, stage):
        """
        A job line's stage must belong to the SAME WorkOrder it's
        being created/assigned on — without this, nothing stops a
        stray cross-WorkOrder (or even cross-org) stage id from
        silently attaching a job line to a completely unrelated
        repair's stage. self.initial_data["work_order"] is reliable
        here because both call sites (WorkOrderJobLineListView.post()
        and the assign-stage endpoint) always set it in the payload
        before this serializer ever validates.
        """
        if stage is None:
            return stage
        work_order_id = self.initial_data.get("work_order")
        if work_order_id and str(stage.work_order_id) != str(work_order_id):
            raise serializers.ValidationError("Tahap tidak sesuai dengan work order ini.")
        return stage


class WorkOrderMaterialLineSerializer(serializers.ModelSerializer):
    part_name = serializers.CharField(source="part.name", read_only=True)
    unit      = serializers.CharField(source="part.unit", read_only=True)

    # 16 Oct 2026 (Phase 21, Task 21.1) -- unit_price_at_time and subtotal
    # removed from the API, not just hidden in the UI. Made's rule (12 Sep
    # note): no price anywhere on a Work Order. unit_price_at_time is also
    # the part's COST price (since the 24 Aug 2026 ledger fix), so this was
    # showing the shop's purchase cost on the WO screen. The model field
    # itself is unchanged -- PartConsumed/WorkOrderCompleted still read it.
    class Meta:
        model  = WorkOrderMaterialLine
        fields = [
            "id", "work_order", "part", "part_name", "unit",
            "quantity", "created_at",
        ]
        read_only_fields = ["id", "part_name", "unit", "created_at"]

    def validate_part(self, part):
        request = self.context.get("request")
        if request is None or request.user.role == "super_admin":
            return part
        if part.organization_id not in _user_org_ids(request):
            raise serializers.ValidationError("Part tidak ditemukan.")
        return part


class WorkOrderStageSerializer(serializers.ModelSerializer):
    # Nested read-only — a stage's own view of exactly which job
    # lines currently belong to it. WorkOrderJobLine's own flat list
    # (on WorkOrderSerializer) stays the full, ungrouped set — this
    # is purely a convenience so the frontend doesn't need to
    # cross-reference two separate lists by hand to render one
    # stage's card.
    job_lines      = WorkOrderJobLineSerializer(many=True, read_only=True)
    assigned_to_name = serializers.CharField(source="assigned_to.name", read_only=True, default=None)
    is_overdue     = serializers.BooleanField(read_only=True)

    class Meta:
        model  = WorkOrderStage
        fields = [
            "id", "work_order", "name", "sequence",
            "assigned_to", "assigned_to_name", "expected_duration_hours",
            "started_at", "completed_at", "is_overdue", "job_lines", "created_at",
        ]
        # started_at/completed_at are deliberately read-only here —
        # they only ever move through start()/complete(), never a
        # direct field write, same discipline as WorkOrder.status
        # never being settable through a plain PUT. assigned_to and
        # expected_duration_hours ARE writable — see
        # WorkOrderStageDetailView.put()'s own allowed-fields list.
        read_only_fields = ["id", "assigned_to_name", "started_at", "completed_at", "is_overdue", "job_lines", "created_at"]

    def validate_assigned_to(self, mechanic):
        request = self.context.get("request")
        if mechanic is None or request is None or request.user.role == "super_admin":
            return mechanic
        if mechanic.organization_id not in _user_org_ids(request):
            raise serializers.ValidationError("Mekanik tidak ditemukan.")
        return mechanic


class WorkOrderSerializer(serializers.ModelSerializer):
    job_lines       = WorkOrderJobLineSerializer(many=True, read_only=True)
    material_lines   = WorkOrderMaterialLineSerializer(many=True, read_only=True)
    stages           = WorkOrderStageSerializer(many=True, read_only=True)
    vehicle_plate    = serializers.CharField(source="vehicle.plate_number", read_only=True)
    customer_name    = serializers.CharField(source="vehicle.customer.name", read_only=True)
    created_by_name  = serializers.CharField(source="created_by.full_name", read_only=True, default=None)
    is_overdue       = serializers.BooleanField(read_only=True)
    assigned_to_name = serializers.CharField(source="assigned_to.name", read_only=True, default=None)

    class Meta:
        model  = WorkOrder
        fields = [
            "id", "vehicle", "vehicle_plate", "customer_name",
            "number", "sequence_number", "status",
            "odometer_km_intake", "received_by", "notes", "work_started_at", "is_overdue",
            "assigned_to", "assigned_to_name",
            "service_record", "job_lines", "material_lines", "stages",
            "created_by", "created_by_name", "created_at", "updated_at",
        ]
        read_only_fields = [
            "id", "vehicle_plate", "customer_name", "number", "sequence_number", "status",
            "work_started_at", "is_overdue", "assigned_to_name",
            "service_record", "job_lines", "material_lines", "stages",
            "created_by", "created_by_name", "created_at", "updated_at",
        ]

    def validate_vehicle(self, vehicle):
        request = self.context.get("request")
        if request is None or request.user.role == "super_admin":
            return vehicle
        if vehicle.organization_id not in _user_org_ids(request):
            raise serializers.ValidationError("Kendaraan tidak ditemukan.")
        return vehicle

    def validate_assigned_to(self, mechanic):
        if mechanic is None:
            return mechanic
        request = self.context.get("request")
        if request is None or request.user.role == "super_admin":
            return mechanic
        if mechanic.organization_id not in _user_org_ids(request):
            raise serializers.ValidationError("Mekanik tidak ditemukan.")
        return mechanic


class WorkOrderListSerializer(WorkOrderSerializer):
    """Lighter version for list views — no nested lines, same
    reasoning as VehicleListSerializer's own trimmed-down shape."""
    class Meta(WorkOrderSerializer.Meta):
        fields = [f for f in WorkOrderSerializer.Meta.fields if f not in ("job_lines", "material_lines", "stages")]
