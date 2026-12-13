# =============================================================================
# === backend/apps/workorders/photo_views.py ===
# =============================================================================
"""
Work Order photo endpoints (13 Dec 2026). Rules live in
apps/workorders/photos.py; this file is only HTTP. Three audiences:

OWNER (normal owner login, only their own shop's data):
    GET  POST  /api/work-orders/<id>/photos/            list (+counts) / upload
    PATCH DEL  /api/work-order-photos/<id>/              change stage/caption / delete
    GET  POST  /api/work-orders/<id>/photo-link/         QR card (POST: ensure, or regenerate)
    GET        /api/work-orders/<id>/photos/zip/         every photo of the WO in one .zip
    GET        /api/vehicles/<id>/photo-folders/         the vehicle's "Galeri Foto" folders

MECHANIC (mechanic login, only WOs assigned to them, only while open):
    GET  POST  /api/mechanic/work-orders/<id>/photos/
    DELETE     /api/mechanic/work-order-photos/<id>/     own photo, within 10 minutes

QR CARD (no login — the token in the URL is the permission):
    GET  POST  /api/photo-upload/<token>/
    DELETE     /api/photo-upload/<token>/photos/<id>/?k=<undo key>   within 10 minutes

FILES (no login — a signed, expiring URL from any of the above):
    GET        /api/work-order-photos/<id>/<full|thumb>/?e=..&s=..[&dl=1]
"""
import io
import uuid
import zipfile

from django.db.models import Count, Max, Q
from django.http import FileResponse, HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import NotFound
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.views import TenantScopedAPIView

from . import photos as P
from .mechanic_auth import IsMechanicAuthenticated, MechanicJWTAuthentication
from .models import Mechanic, WorkOrder, WorkOrderPhoto, WorkOrderStage
from .photo_images import PhotoRejected
from .qr import qr_matrix

STATUS_LABELS = dict(WorkOrder.STATUS_CHOICES)


def _is_uuid(value):
    try:
        uuid.UUID(str(value))
        return True
    except ValueError:
        return False


def _bad(message, code=status.HTTP_400_BAD_REQUEST):
    return Response({"success": False, "message": message}, status=code)


def _wo_summary(wo):
    return {
        "id":            str(wo.id),
        "number":        wo.number,
        "status":        wo.status,
        "status_label":  STATUS_LABELS.get(wo.status, wo.status),
        "plate_number":  wo.vehicle.plate_number,
        "vehicle_model": wo.vehicle.model,
    }


def _list_body(wo, photos):
    return {
        "success":      True,
        "work_order":   _wo_summary(wo),
        "photos":       [P.photo_payload(p) for p in photos],
        "counts":       P.stage_counts(photos),
        "total_bytes":  sum(p.size_bytes for p in photos),
        "limit":        P.MAX_PHOTOS_PER_WO,
        "can_upload":   wo.status != "CANCELLED",
    }


def _wo_photos(wo):
    return list(P.photos_queryset().filter(work_order=wo))


# -- owner --------------------------------------------------------------------

class WorkOrderPhotoListView(TenantScopedAPIView):
    model = WorkOrder

    def get(self, request, pk):
        wo = self.get_object(pk)
        return Response(_list_body(wo, _wo_photos(wo)))

    def post(self, request, pk):
        wo = self.get_object(pk)
        mechanic = None
        mechanic_id = request.data.get("taken_by_mechanic") or None
        if mechanic_id:
            mechanic = Mechanic.objects.filter(
                organization_id=wo.organization_id, id=mechanic_id,
            ).first() if _is_uuid(mechanic_id) else None
            if mechanic is None:
                return _bad("Mekanik tidak ditemukan di bengkel ini.")
        try:
            photo = P.create_photo(
                wo, request.FILES.get("image"),
                stage=request.data.get("stage", ""), caption=request.data.get("caption", ""),
                source=WorkOrderPhoto.Source.OWNER, mechanic=mechanic, user=request.user,
            )
        except PhotoRejected as e:
            return _bad(str(e))
        photo = P.photos_queryset().get(pk=photo.pk)
        return Response({"success": True, "photo": P.photo_payload(photo)}, status=status.HTTP_201_CREATED)


class WorkOrderPhotoDetailView(TenantScopedAPIView):
    model = WorkOrderPhoto

    def patch(self, request, pk):
        photo = self.get_object(pk)
        try:
            P.update_photo(photo, stage=request.data.get("stage"), caption=request.data.get("caption"))
        except PhotoRejected as e:
            return _bad(str(e))
        photo = P.photos_queryset().get(pk=photo.pk)
        return Response({"success": True, "photo": P.photo_payload(photo)})

    def delete(self, request, pk):
        P.delete_photo(self.get_object(pk))
        return Response({"success": True, "message": "Foto dihapus."})


def _link_body(link):
    url = P.photo_link_url(link)
    return {
        "id":           str(link.id),
        "url":          url,
        "qr":           qr_matrix(url),
        "is_usable":    P.link_is_usable(link),
        "created_at":   link.created_at,
        "upload_count": link.upload_count,
        "last_used_at": link.last_used_at,
    }


class WorkOrderPhotoLinkView(TenantScopedAPIView):
    model = WorkOrder

    def get(self, request, pk):
        wo = self.get_object(pk)
        link = wo.photo_links.filter(is_revoked=False).order_by("-created_at").first()
        return Response({"success": True, "link": _link_body(link) if link else None})

    def post(self, request, pk):
        wo = self.get_object(pk)
        if wo.status not in P.ACTIVE_WO_STATUSES:
            return _bad("Kode QR hanya untuk Work Order yang masih berjalan.")
        regenerate = request.data.get("regenerate") in (True, "true", "1", 1)
        link = P.get_or_create_photo_link(wo, user=request.user, regenerate=regenerate)
        return Response({"success": True, "link": _link_body(link)})


class WorkOrderPhotoZipView(TenantScopedAPIView):
    model = WorkOrder

    def get(self, request, pk):
        wo = self.get_object(pk)
        photos = _wo_photos(wo)
        if not photos:
            return _bad("Belum ada foto di Work Order ini.", status.HTTP_404_NOT_FOUND)
        buf = io.BytesIO()
        used = set()
        # WebP is already compressed: ZIP_STORED keeps this fast and light.
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
            for photo in photos:
                name = P.download_filename(photo)
                base, n = name[:-5], 2
                while name in used:
                    name, n = f"{base}-{n}.webp", n + 1
                used.add(name)
                try:
                    with P.default_storage.open(photo.image.name, "rb") as fh:
                        zf.writestr(name, fh.read())
                except FileNotFoundError:
                    continue
        plate = "".join(ch for ch in wo.vehicle.plate_number if ch.isalnum()) or "foto"
        response = HttpResponse(buf.getvalue(), content_type="application/zip")
        response["Content-Disposition"] = f'attachment; filename="Foto_{plate}_WO{wo.number}.zip"'
        return response


class VehiclePhotoFoldersView(TenantScopedAPIView):
    """One "folder" per Work Order (visit) that has photos, newest first."""
    model = WorkOrder

    def get(self, request, vehicle_id):
        orders = (
            self.get_queryset().filter(vehicle_id=vehicle_id)
            .annotate(
                photo_count=Count("photos"),
                before=Count("photos", filter=Q(photos__stage="BEFORE")),
                finding=Count("photos", filter=Q(photos__stage="FINDING")),
                after=Count("photos", filter=Q(photos__stage="AFTER")),
                last_photo_at=Max("photos__created_at"),
            )
            .filter(photo_count__gt=0)
            .select_related("assigned_to", "service_record", "vehicle")
            .order_by("-created_at")
        )
        folders = []
        for wo in orders:
            cover = P.photos_queryset().filter(work_order=wo).order_by("created_at").first()
            folders.append({
                **_wo_summary(wo),
                "date":           wo.service_record.service_date if wo.service_record_id else timezone.localtime(wo.created_at).date(),
                "mechanic_name":  wo.assigned_to.name if wo.assigned_to_id else "",
                "photo_count":    wo.photo_count,
                "counts":         {"BEFORE": wo.before, "FINDING": wo.finding, "AFTER": wo.after},
                "last_photo_at":  wo.last_photo_at,
                "cover_thumb_url": P.file_url(cover, "thumb") if cover else None,
            })
        return Response({"success": True, "folders": folders})


# -- files ----------------------------------------------------------------------

class WorkOrderPhotoFileView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request, pk, variant):
        download = request.query_params.get("dl") == "1"
        if not P.verify_file_signature(pk, variant, request.query_params.get("e"),
                                       request.query_params.get("s"), download):
            return HttpResponse("Link foto tidak berlaku lagi — muat ulang halaman.", status=403,
                                content_type="text/plain; charset=utf-8")
        photo = P.photos_queryset().filter(pk=pk).first()
        if photo is None:
            raise NotFound("Foto tidak ditemukan.")
        name = photo.image.name if variant == "full" else photo.thumbnail.name
        try:
            fh = P.default_storage.open(name, "rb")
        except FileNotFoundError:
            raise NotFound("Foto tidak ditemukan.")
        response = FileResponse(fh, content_type="image/webp")
        response["Cache-Control"] = "private, max-age=3600"
        response["X-Content-Type-Options"] = "nosniff"
        if download:
            response["Content-Disposition"] = f'attachment; filename="{P.download_filename(photo)}"'
        return response


# -- mechanic login -------------------------------------------------------------

class _MechanicView(APIView):
    authentication_classes = [MechanicJWTAuthentication]
    permission_classes = [IsMechanicAuthenticated]

    def _work_order(self, request, pk):
        wo = WorkOrder.objects.select_related("vehicle").filter(
            pk=pk, organization_id=request.user.organization_id,
        ).first()
        if wo is None or not P.mechanic_can_access(request.user.mechanic, wo):
            raise NotFound("Work Order ini tidak ditugaskan ke Anda, atau sudah selesai.")
        return wo


class MechanicWorkOrderPhotosView(_MechanicView):

    def get(self, request, pk):
        wo = self._work_order(request, pk)
        photos = _wo_photos(wo)
        body = _list_body(wo, photos)
        now = timezone.now()
        mechanic = request.user.mechanic
        for item, photo in zip(body["photos"], photos):
            item.pop("download_url", None)
            item["can_delete"] = P.uploader_may_delete(photo, mechanic=mechanic, now=now)
        body["mechanic"] = {"id": str(mechanic.id), "name": mechanic.name}
        return Response(body)

    def post(self, request, pk):
        wo = self._work_order(request, pk)
        try:
            photo = P.create_photo(
                wo, request.FILES.get("image"),
                stage=request.data.get("stage", ""), caption=request.data.get("caption", ""),
                source=WorkOrderPhoto.Source.MECHANIC, mechanic=request.user.mechanic,
            )
        except PhotoRejected as e:
            return _bad(str(e))
        photo = P.photos_queryset().get(pk=photo.pk)
        item = P.photo_payload(photo)
        item.pop("download_url", None)
        item["can_delete"] = True
        return Response({"success": True, "photo": item}, status=status.HTTP_201_CREATED)


class MechanicPhotoDeleteView(_MechanicView):

    def delete(self, request, pk):
        photo = P.photos_queryset().filter(pk=pk, organization_id=request.user.organization_id).first()
        if photo is None:
            raise NotFound("Foto tidak ditemukan.")
        if not P.uploader_may_delete(photo, mechanic=request.user.mechanic):
            return _bad("Foto hanya bisa dihapus oleh pengunggahnya dalam 10 menit. "
                        "Minta admin bengkel untuk menghapusnya.", status.HTTP_403_FORBIDDEN)
        P.delete_photo(photo)
        return Response({"success": True, "message": "Foto dihapus."})


# -- QR card ------------------------------------------------------------------

class _PhotoLinkView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def _link(self, token):
        link, error = P.resolve_photo_link(token)
        if link is None:
            return None, _bad(error, status.HTTP_410_GONE if error == P.MSG_LINK_EXPIRED else status.HTTP_404_NOT_FOUND)
        return link, None


class PhotoUploadLinkView(_PhotoLinkView):

    def get(self, request, token):
        link, error = self._link(token)
        if error:
            return error
        wo = link.work_order
        assigned_ids = set(
            WorkOrderStage.objects.filter(work_order=wo, assigned_to__isnull=False)
            .values_list("assigned_to_id", flat=True)
        )
        if wo.assigned_to_id:
            assigned_ids.add(wo.assigned_to_id)
        mechanics = [
            {"id": str(m.id), "name": m.name, "assigned": m.id in assigned_ids}
            for m in Mechanic.objects.filter(organization_id=wo.organization_id, is_active=True).order_by("name")
        ]
        mechanics.sort(key=lambda m: (not m["assigned"], m["name"].lower()))
        photos = list(WorkOrderPhoto.objects.filter(work_order=wo).only("stage"))
        return Response({
            "success":      True,
            "organization": {"name": link.organization.name},
            "work_order":   _wo_summary(wo),
            "mechanics":    mechanics,
            "counts":       P.stage_counts(photos),
            "photo_count":  len(photos),
            "limit":        P.MAX_PHOTOS_PER_WO,
        })

    def post(self, request, token):
        link, error = self._link(token)
        if error:
            return error
        wo = link.work_order
        mechanic_id = request.data.get("mechanic") or ""
        mechanic = Mechanic.objects.filter(
            organization_id=wo.organization_id, id=mechanic_id, is_active=True,
        ).first() if _is_uuid(mechanic_id) else None
        if mechanic is None:
            return _bad("Pilih nama Anda dulu (siapa yang memotret).")
        try:
            photo = P.create_photo(
                wo, request.FILES.get("image"),
                stage=request.data.get("stage", ""), caption=request.data.get("caption", ""),
                source=WorkOrderPhoto.Source.QR, mechanic=mechanic,
            )
        except PhotoRejected as e:
            return _bad(str(e))
        P.record_link_use(link)
        photo = P.photos_queryset().get(pk=photo.pk)
        item = P.photo_payload(photo)
        item.pop("download_url", None)
        item["delete_key"] = P.delete_key(photo)
        return Response({"success": True, "photo": item}, status=status.HTTP_201_CREATED)


class PhotoUploadLinkDeleteView(_PhotoLinkView):

    def delete(self, request, token, photo_id):
        link, error = self._link(token)
        if error:
            return error
        photo = WorkOrderPhoto.objects.filter(pk=photo_id, work_order=link.work_order).first()
        if photo is None:
            raise NotFound("Foto tidak ditemukan.")
        if photo.source != WorkOrderPhoto.Source.QR or not P.verify_delete_key(photo, request.query_params.get("k")):
            return _bad("Foto hanya bisa dihapus dalam 10 menit setelah dikirim, dari HP yang mengirimnya.",
                        status.HTTP_403_FORBIDDEN)
        P.delete_photo(photo)
        return Response({"success": True, "message": "Foto dihapus."})
