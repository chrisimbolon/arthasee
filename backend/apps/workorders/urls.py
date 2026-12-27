# =============================================================================
# === backend/apps/workorders/urls.py ===
# =============================================================================
from django.urls import path

from .action_items import DashboardActionItemsView
from .mechanic_views import (MechanicAuthLoginView, MechanicChangePinView,
                             MechanicLoginResetPinView, MechanicLoginView,
                             MechanicMeView)
from .photo_views import (MechanicPhotoDeleteView, MechanicWorkOrderPhotosView,
                          PhotoUploadLinkDeleteView, PhotoUploadLinkView,
                          VehiclePhotoFoldersView, WorkOrderPhotoDetailView,
                          WorkOrderPhotoFileView, WorkOrderPhotoLinkView,
                          WorkOrderPhotoListView, WorkOrderPhotoZipView)
from .views import (ActiveJobsView, DashboardSummaryView, MechanicDetailView,
                    MechanicListView, MechanicMonthlyProgressView,
                    VehicleUnpaidJobsView,
                    WorkOrderCancelView, WorkOrderCloseView,
                    WorkOrderDetailView, WorkOrderFilterOptionsView,
                    WorkOrderJobLineAssignStageView,
                    WorkOrderJobLineDetailView, WorkOrderJobLineListView,
                    WorkOrderJobLineToggleView, WorkOrderJobTicketPdfView,
                    WorkOrderListView, WorkOrderMasterListView,
                    WorkOrderMaterialLineDetailView,
                    WorkOrderMaterialLineListView, WorkOrderStageCompleteView,
                    WorkOrderStageDetailView, WorkOrderStageListView,
                    WorkOrderStageStartView, WorkOrderStatusUpdateView)

urlpatterns = [
    path("vehicles/<uuid:vehicle_id>/work-orders/", WorkOrderListView.as_view(), name="work-order-list"),
    path("vehicles/<uuid:vehicle_id>/unpaid-jobs/", VehicleUnpaidJobsView.as_view(), name="vehicle-unpaid-jobs"),

    # 16 Sep 2026 — real, previously-missing global work order master
    # list ("Pekerjaan Aktif" broadened into a full historical+active
    # roster). Deliberately separate from work-orders/active/ below —
    # that endpoint and its own view stay completely untouched.
    path("work-orders/", WorkOrderMasterListView.as_view(), name="work-order-master-list"),

    # B2 in the sprint review — a full roster of everything currently
    # in motion, not just overdue. Listed before the <uuid:pk> route
    # below on purpose, matching convention, even though uuid's own
    # format validation means "active" was never actually going to
    # match it by accident.
    path("work-orders/active/", ActiveJobsView.as_view(), name="work-order-active"),
    path("work-orders/filter-options/", WorkOrderFilterOptionsView.as_view(), name="work-order-filter-options"),

    path("work-orders/<uuid:pk>/",         WorkOrderDetailView.as_view(),       name="work-order-detail"),
    path("work-orders/<uuid:pk>/status/",  WorkOrderStatusUpdateView.as_view(), name="work-order-status"),
    path("work-orders/<uuid:pk>/close/",   WorkOrderCloseView.as_view(),        name="work-order-close"),
    path("work-orders/<uuid:pk>/cancel/",  WorkOrderCancelView.as_view(),       name="work-order-cancel"),

    # Made's own confirmed answer, 1 Aug: internal, no-price job
    # ticket for the mechanic, available once status leaves "OPEN".
    # No trailing slash — matches EstimateQuotationPdfView's own
    # "quotation.pdf" route exactly, same real-file-not-JSON reasoning.
    path("work-orders/<uuid:pk>/job-ticket.pdf",
         WorkOrderJobTicketPdfView.as_view(), name="work-order-job-ticket-pdf"),

    path("work-orders/<uuid:work_order_id>/job-lines/",
         WorkOrderJobLineListView.as_view(), name="work-order-job-line-list"),
    # Chris's own explicit ask, 2 Aug: a job line had no edit or
    # delete path at all before this — only toggle/assign-stage did.
    path("work-orders/job-lines/<uuid:pk>/",
         WorkOrderJobLineDetailView.as_view(), name="work-order-job-line-detail"),
    path("work-orders/job-lines/<uuid:pk>/toggle/",
         WorkOrderJobLineToggleView.as_view(), name="work-order-job-line-toggle"),
    path("work-orders/job-lines/<uuid:pk>/assign-stage/",
         WorkOrderJobLineAssignStageView.as_view(), name="work-order-job-line-assign-stage"),

    path("work-orders/<uuid:work_order_id>/material-lines/",
         WorkOrderMaterialLineListView.as_view(), name="work-order-material-line-list"),
    path("work-orders/material-lines/<uuid:pk>/",
         WorkOrderMaterialLineDetailView.as_view(), name="work-order-material-line-detail"),

    # Made's own request — custom, per-repair stage tracking. See
    # WorkOrderStage's own docstring in models.py for why this is a
    # separate, additive concept from WorkOrder.status.
    path("work-orders/<uuid:work_order_id>/stages/",
         WorkOrderStageListView.as_view(), name="work-order-stage-list"),
    path("work-orders/stages/<uuid:pk>/",
         WorkOrderStageDetailView.as_view(), name="work-order-stage-detail"),
    path("work-orders/stages/<uuid:pk>/start/",
         WorkOrderStageStartView.as_view(), name="work-order-stage-start"),
    path("work-orders/stages/<uuid:pk>/complete/",
         WorkOrderStageCompleteView.as_view(), name="work-order-stage-complete"),

    # Made's own 28 Jul Owner Dashboard requirements — Mechanic is a
    # lightweight roster (optional mechanic logins: see the end of this list), and
    # dashboard/summary/ aggregates across Mechanic/WorkOrder/
    # WorkOrderStage in one call for a single dashboard screen.
    # 29 Aug 2026 — real monthly labor-revenue tracking per mechanic.
    # Placed ahead of mechanics/<uuid:pk>/, same convention as
    # work-orders/active/ ahead of work-orders/<uuid:pk>/ above.
    path("mechanics/monthly-progress/", MechanicMonthlyProgressView.as_view(), name="mechanic-monthly-progress"),
    path("mechanics/", MechanicListView.as_view(), name="mechanic-list"),
    path("mechanics/<uuid:pk>/", MechanicDetailView.as_view(), name="mechanic-detail"),
    path("dashboard/summary/", DashboardSummaryView.as_view(), name="dashboard-summary"),
    # 14 Dec 2026 — "Perlu tindakan Anda": estimates to approve, WOs to close.
    path("dashboard/action-items/", DashboardActionItemsView.as_view(), name="dashboard-action-items"),

    # 13 Dec 2026 — mechanic phone + PIN login (apps/workorders/
    # mechanic_views.py). Owner side: turn a mechanic's login on/off,
    # resend a PIN. Mechanic side: its own token type, its own routes.
    path("mechanics/<uuid:pk>/login/", MechanicLoginView.as_view(), name="mechanic-login"),
    path("mechanics/<uuid:pk>/login/reset-pin/",
         MechanicLoginResetPinView.as_view(), name="mechanic-login-reset-pin"),
    path("mechanic-auth/login/", MechanicAuthLoginView.as_view(), name="mechanic-auth-login"),
    path("mechanic/me/", MechanicMeView.as_view(), name="mechanic-me"),
    path("mechanic/change-pin/", MechanicChangePinView.as_view(), name="mechanic-change-pin"),

    # 13 Dec 2026 — Work Order photos (apps/workorders/photo_views.py).
    path("work-orders/<uuid:pk>/photos/", WorkOrderPhotoListView.as_view(), name="work-order-photos"),
    path("work-orders/<uuid:pk>/photos/zip/", WorkOrderPhotoZipView.as_view(), name="work-order-photos-zip"),
    path("work-orders/<uuid:pk>/photo-link/", WorkOrderPhotoLinkView.as_view(), name="work-order-photo-link"),
    path("work-order-photos/<uuid:pk>/", WorkOrderPhotoDetailView.as_view(), name="work-order-photo-detail"),
    path("work-order-photos/<uuid:pk>/<str:variant>/",
         WorkOrderPhotoFileView.as_view(), name="work-order-photo-file"),
    path("vehicles/<uuid:vehicle_id>/photo-folders/",
         VehiclePhotoFoldersView.as_view(), name="vehicle-photo-folders"),
    path("mechanic/work-orders/<uuid:pk>/photos/",
         MechanicWorkOrderPhotosView.as_view(), name="mechanic-work-order-photos"),
    path("mechanic/work-order-photos/<uuid:pk>/",
         MechanicPhotoDeleteView.as_view(), name="mechanic-work-order-photo-delete"),
    path("photo-upload/<str:token>/", PhotoUploadLinkView.as_view(), name="photo-upload-link"),
    path("photo-upload/<str:token>/photos/<uuid:photo_id>/",
         PhotoUploadLinkDeleteView.as_view(), name="photo-upload-link-delete"),
]
