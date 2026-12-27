from django.contrib import admin

from .models import (UnpaidJobOverride, WorkOrder, WorkOrderJobLine,
                     WorkOrderMaterialLine, WorkOrderSequence)


class WorkOrderJobLineInline(admin.TabularInline):
    model = WorkOrderJobLine
    extra = 0


class WorkOrderMaterialLineInline(admin.TabularInline):
    model = WorkOrderMaterialLine
    extra = 0
    readonly_fields = ("part", "quantity", "unit_price_at_time")


@admin.register(WorkOrder)
class WorkOrderAdmin(admin.ModelAdmin):
    list_display  = ("number", "vehicle", "status", "received_by", "created_at")
    list_filter   = ("status",)
    search_fields = ("number", "vehicle__plate_number")
    inlines       = [WorkOrderJobLineInline, WorkOrderMaterialLineInline]
    readonly_fields = ("number", "sequence_number", "service_record", "created_at", "updated_at")


@admin.register(UnpaidJobOverride)
class UnpaidJobOverrideAdmin(admin.ModelAdmin):
    """Read-only: a record of a decision, not something to edit."""
    list_display  = ("created_at", "vehicle", "amount", "invoice_numbers", "allowed_by", "reason")
    search_fields = ("vehicle__plate_number", "invoice_numbers")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(WorkOrderSequence)
class WorkOrderSequenceAdmin(admin.ModelAdmin):
    list_display = ("organization", "last_sequence")
