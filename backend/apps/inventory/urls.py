from apps.purchasing.views import SupplierPartCodeListCreateView
from django.urls import path

from .views import (PartDetailView, PartHistoryView, PartListView,
                    PartFitmentsView, PartGroupPricesView, PartMovementHistoryView,
                    PartRestockAlertsView, PartStockSummaryView,
                    PartUsageListView, StockAdjustmentListView,
                    StockOpnameSessionCompleteView,
                    StockOpnameSessionDetailView, StockOpnameSessionListView,
                    VehicleCatalogModelView, VehicleCatalogView)

urlpatterns = [
    # Placed before parts/<uuid:pk>/ as a clean, predictable
    # convention — not strictly required for correctness here, since
    # Django's uuid converter matches against a strict regex and
    # "stock-summary" simply fails that pattern, falling through to
    # the next url() automatically either way. Worth being precise
    # about that rather than asserting a risk that isn't real.
    path("parts/stock-summary/", PartStockSummaryView.as_view(), name="part-stock-summary"),
    # 12 Dec 2026 — "Stok Perlu Diisi" on Ringkasan.
    path("parts/restock-alerts/", PartRestockAlertsView.as_view(), name="part-restock-alerts"),

    path("parts/",              PartListView.as_view(),   name="part-list"),
    path("parts/<uuid:pk>/",    PartDetailView.as_view(), name="part-detail"),
    path("parts/<uuid:pk>/history/", PartHistoryView.as_view(), name="part-history"),
    # 12 Dec 2026 — "Cocok untuk kendaraan" (part fitment).
    path("parts/<uuid:pk>/fitments/", PartFitmentsView.as_view(), name="part-fitments"),
    # 27 Dec 2026 — Golongan Harga.
    path("parts/<uuid:pk>/group-prices/", PartGroupPricesView.as_view(), name="part-group-prices"),
    path("vehicle-catalog/", VehicleCatalogView.as_view(), name="vehicle-catalog"),
    path("vehicle-catalog/models/", VehicleCatalogModelView.as_view(), name="vehicle-catalog-models"),

    path("parts/<uuid:part_id>/adjustments/",
         StockAdjustmentListView.as_view(), name="stock-adjustment-list"),
    path("parts/<uuid:part_id>/movements/",
         PartMovementHistoryView.as_view(), name="part-movement-history"),

    # Real model lives in apps.purchasing (SupplierPartCode) — this
    # view is imported cross-app deliberately, mounted here so
    # "everything about one specific part" stays under one consistent
    # URL namespace. See SupplierPartCodeListCreateView's own
    # docstring for the full reasoning.
    path("parts/<uuid:part_id>/supplier-codes/",
         SupplierPartCodeListCreateView.as_view(), name="part-supplier-code-list-create"),

    path("service-records/<uuid:service_record_id>/part-usages/",
         PartUsageListView.as_view(), name="part-usage-list"),

    # Sprint 7, Task 7.3 — Stock Opname. Deliberately flat, same
    # "stock-opname/", not "inventory/stock-opname/" — matching every
    # route above exactly. Same ordering discipline as parts/
    # above: the more specific "<pk>/complete/" path is placed after
    # the plain "<pk>/" path per Django convention (most specific
    # last isn't required here either, since "complete" can't match
    # the bare <uuid:pk> converter — same non-issue as stock-summary/
    # above — but grouped together for readability).
    path("stock-opname/",             StockOpnameSessionListView.as_view(),    name="stock-opname-list"),
    path("stock-opname/<uuid:pk>/",   StockOpnameSessionDetailView.as_view(),  name="stock-opname-detail"),
    path("stock-opname/<uuid:pk>/complete/",
         StockOpnameSessionCompleteView.as_view(), name="stock-opname-complete"),
]
