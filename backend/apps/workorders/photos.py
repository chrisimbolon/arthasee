# =============================================================================
# === backend/apps/workorders/photos.py ===
# =============================================================================
"""
Work Order photos (13 Dec 2026) — every rule in one place; the views
(apps/workorders/photo_views.py) only do HTTP.

  * Storing: process (photo_images.py) OUTSIDE any lock, then save both
    files and the row inside one transaction that also locks the Work
    Order row — so two phones uploading at once can't push a Work Order
    past MAX_PHOTOS_PER_WO, and a failed save leaves no orphan files.
  * Deleting: the row goes first; its files are removed only after the
    transaction commits (a rolled-back delete never loses a file).
  * Viewing: files are never public. Every URL the API hands out is
    signed (HMAC) and expires; the same URL is reused within the hour so
    browsers can cache thumbnails. Leaking a URL leaks one photo for at
    most two hours, never a folder.
  * QR card: the token is the link's id + an HMAC of it (nothing secret
    stored), only valid while the link isn't revoked AND its Work Order
    is still open (Terbuka / Dikerjakan / QC).
  * Mechanic login: only Work Orders assigned to that mechanic (whole
    job or one of its stages), only while open.
  * Undo window: whoever uploaded through the QR card or the mechanic
    login can delete their own photo for 10 minutes (wrong car, blurry);
    after that only the owner can.
"""
import hmac
import re
import time
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from django.utils.crypto import salted_hmac

from .models import WorkOrder, WorkOrderPhoto, WorkOrderPhotoLink, WorkOrderStage
from .photo_images import PhotoRejected, process_photo

ACTIVE_WO_STATUSES = ("OPEN", "IN_PROGRESS", "QC")
MAX_PHOTOS_PER_WO = 60
UPLOADER_DELETE_WINDOW = timedelta(minutes=10)
FILE_VARIANTS = ("full", "thumb")

MSG_LIMIT = f"Batas {MAX_PHOTOS_PER_WO} foto per Work Order sudah tercapai. Hapus foto yang tidak perlu dulu."
MSG_STAGE = "Pilih tahap foto: Sebelum, Temuan atau Sesudah."
MSG_CANCELLED = "Work Order ini sudah dibatalkan — tidak bisa menambah foto."
MSG_NO_FILE = "Pilih atau ambil foto dulu."
MSG_LINK_INVALID = "Kode QR ini tidak dikenal. Minta kartu QR terbaru ke admin bengkel."
MSG_LINK_EXPIRED = ("Kode QR ini sudah tidak berlaku — Work Order sudah selesai/dibatalkan, "
                    "atau kodenya sudah dibuat ulang.")

STAGE_LABELS = dict(WorkOrderPhoto.Stage.choices)


# -- storing / deleting -------------------------------------------------------

def _paths(photo):
    base = f"private/wo-photos/{photo.organization_id}/{photo.work_order_id}/{photo.id}"
    return f"{base}.webp", f"{base}_t.webp"


def _delete_files(names):
    for name in names:
        if not name:
            continue
        try:
            default_storage.delete(name)
        except Exception:
            # A file that can't be removed is wasted space, never a
            # broken page — it's no longer referenced by any row.
            pass


def create_photo(work_order, upload, *, stage, caption="", source, mechanic=None, user=None):
    if upload is None:
        raise PhotoRejected(MSG_NO_FILE)
    if stage not in STAGE_LABELS:
        raise PhotoRejected(MSG_STAGE)
    if work_order.status == "CANCELLED":
        raise PhotoRejected(MSG_CANCELLED)
    if WorkOrderPhoto.objects.filter(work_order=work_order).count() >= MAX_PHOTOS_PER_WO:
        raise PhotoRejected(MSG_LIMIT)          # cheap early answer, re-checked under the lock

    processed = process_photo(upload, getattr(upload, "size", None))

    photo = WorkOrderPhoto(
        id=uuid.uuid4(),
        organization_id=work_order.organization_id,
        work_order=work_order,
        vehicle_id=work_order.vehicle_id,
        stage=stage,
        caption=(caption or "").strip()[:200],
        width=processed.width,
        height=processed.height,
        size_bytes=len(processed.full),
        thumb_size_bytes=len(processed.thumb),
        source=source,
        taken_by_mechanic=mechanic,
        uploaded_by=user,
    )
    full_name, thumb_name = _paths(photo)
    saved = []
    try:
        with transaction.atomic():
            WorkOrder.objects.select_for_update().filter(pk=work_order.pk).values("pk").first()
            if WorkOrderPhoto.objects.filter(work_order=work_order).count() >= MAX_PHOTOS_PER_WO:
                raise PhotoRejected(MSG_LIMIT)
            photo.image.name = default_storage.save(full_name, ContentFile(processed.full))
            saved.append(photo.image.name)
            photo.thumbnail.name = default_storage.save(thumb_name, ContentFile(processed.thumb))
            saved.append(photo.thumbnail.name)
            photo.save()
    except BaseException:
        _delete_files(saved)
        raise
    return photo


def delete_photo(photo):
    names = [photo.image.name, photo.thumbnail.name]
    with transaction.atomic():
        photo.delete()
        transaction.on_commit(lambda: _delete_files(names))


def update_photo(photo, *, stage=None, caption=None):
    fields = []
    if stage is not None:
        if stage not in STAGE_LABELS:
            raise PhotoRejected(MSG_STAGE)
        photo.stage = stage
        fields.append("stage")
    if caption is not None:
        photo.caption = str(caption).strip()[:200]
        fields.append("caption")
    if fields:
        photo.save(update_fields=fields)
    return photo


# -- signed file URLs ------------------------------------------------------------

def _file_sig(photo_id, variant, exp, download):
    msg = f"{photo_id}:{variant}:{exp}:{1 if download else 0}"
    return salted_hmac("apps.workorders.photos.file", msg, algorithm="sha256").hexdigest()[:32]


def file_url(photo, variant, *, download=False, now=None):
    """
    "/api/work-order-photos/<id>/<variant>/?e=..&s=.." — valid until the
    end of the NEXT whole hour (1–2 h), so the URL stays identical for
    an hour and browsers cache the image.
    """
    now = int(now if now is not None else time.time())
    exp = (now // 3600 + 2) * 3600
    url = f"/api/work-order-photos/{photo.id}/{variant}/?e={exp}&s={_file_sig(photo.id, variant, exp, download)}"
    return url + ("&dl=1" if download else "")


def verify_file_signature(photo_id, variant, exp, sig, download, *, now=None):
    if variant not in FILE_VARIANTS:
        return False
    try:
        exp = int(exp)
    except (TypeError, ValueError):
        return False
    now = int(now if now is not None else time.time())
    if exp < now:
        return False
    return hmac.compare_digest(str(sig or ""), _file_sig(photo_id, variant, exp, download))


def download_filename(photo):
    plate = re.sub(r"[^A-Za-z0-9]", "", photo.vehicle.plate_number or "") or "foto"
    number = re.sub(r"[^A-Za-z0-9]", "", str(photo.work_order.number)) or "WO"
    stamp = timezone.localtime(photo.created_at).strftime("%Y%m%d-%H%M%S")
    stage = STAGE_LABELS.get(photo.stage, photo.stage)
    return f"{plate}_WO{number}_{stage}_{stamp}.webp"


def photo_payload(photo):
    """What every viewer may see about a photo (no file paths)."""
    who = ""
    if photo.taken_by_mechanic_id:
        who = photo.taken_by_mechanic.name
    elif photo.uploaded_by_id:
        who = photo.uploaded_by.full_name or ""
    return {
        "id":                str(photo.id),
        "work_order":        str(photo.work_order_id),
        "work_order_number": photo.work_order.number,
        "stage":             photo.stage,
        "stage_label":       STAGE_LABELS.get(photo.stage, photo.stage),
        "caption":           photo.caption,
        "width":             photo.width,
        "height":            photo.height,
        "size_bytes":        photo.size_bytes,
        "source":            photo.source,
        "taken_by":          who,
        "created_at":        photo.created_at,
        "thumb_url":         file_url(photo, "thumb"),
        "full_url":          file_url(photo, "full"),
        "download_url":      file_url(photo, "full", download=True),
    }


def photos_queryset():
    return WorkOrderPhoto.objects.select_related(
        "work_order", "vehicle", "taken_by_mechanic", "uploaded_by",
    )


def stage_counts(photos):
    counts = {key: 0 for key in STAGE_LABELS}
    for p in photos:
        counts[p.stage] = counts.get(p.stage, 0) + 1
    return counts


# -- QR links -----------------------------------------------------------------

_TOKEN_RE = re.compile(r"^[0-9a-f]{56}$")


def _link_mac(link_id_hex):
    return salted_hmac("apps.workorders.photos.link", link_id_hex, algorithm="sha256").hexdigest()[:24]


def photo_link_token(link):
    return link.id.hex + _link_mac(link.id.hex)


def photo_link_url(link):
    base = getattr(settings, "FRONTEND_BASE_URL", "http://localhost:3000").rstrip("/")
    return f"{base}/foto?t={photo_link_token(link)}"


def get_or_create_photo_link(work_order, *, user=None, regenerate=False):
    with transaction.atomic():
        WorkOrder.objects.select_for_update().filter(pk=work_order.pk).values("pk").first()
        active = work_order.photo_links.filter(is_revoked=False).order_by("-created_at")
        if regenerate:
            active.update(is_revoked=True)
        else:
            current = active.first()
            if current is not None:
                return current
        return WorkOrderPhotoLink.objects.create(
            organization_id=work_order.organization_id, work_order=work_order, created_by=user,
        )


def resolve_photo_link(token):
    """Returns (link, None) when usable, else (None, message)."""
    token = (token or "").strip().lower()
    if not _TOKEN_RE.match(token):
        return None, MSG_LINK_INVALID
    link_hex, mac = token[:32], token[32:]
    if not hmac.compare_digest(mac, _link_mac(link_hex)):
        return None, MSG_LINK_INVALID
    link = (
        WorkOrderPhotoLink.objects
        .select_related("work_order__vehicle", "work_order__assigned_to", "organization")
        .filter(id=uuid.UUID(hex=link_hex)).first()
    )
    if link is None:
        return None, MSG_LINK_INVALID
    if (link.is_revoked or link.work_order.status not in ACTIVE_WO_STATUSES
            or not link.organization.is_active):
        return None, MSG_LINK_EXPIRED
    return link, None


def link_is_usable(link):
    return (not link.is_revoked and link.work_order.status in ACTIVE_WO_STATUSES)


def record_link_use(link):
    WorkOrderPhotoLink.objects.filter(pk=link.pk).update(
        upload_count=F("upload_count") + 1, last_used_at=timezone.now(),
    )


# -- undo keys (QR uploads) ---------------------------------------------------

def _delete_key_mac(photo_id, exp):
    return salted_hmac("apps.workorders.photos.undo", f"{photo_id}:{exp}", algorithm="sha256").hexdigest()[:32]


def delete_key(photo, *, now=None):
    exp = int(now if now is not None else time.time()) + int(UPLOADER_DELETE_WINDOW.total_seconds())
    return f"{exp}.{_delete_key_mac(photo.id, exp)}"


def verify_delete_key(photo, key, *, now=None):
    try:
        exp_text, mac = str(key or "").split(".", 1)
        exp = int(exp_text)
    except ValueError:
        return False
    if exp < int(now if now is not None else time.time()):
        return False
    return hmac.compare_digest(mac, _delete_key_mac(photo.id, exp))


# -- mechanic access ----------------------------------------------------------

def mechanic_can_access(mechanic, work_order):
    if work_order.organization_id != mechanic.organization_id:
        return False
    if work_order.status not in ACTIVE_WO_STATUSES:
        return False
    if work_order.assigned_to_id == mechanic.id:
        return True
    return WorkOrderStage.objects.filter(work_order=work_order, assigned_to=mechanic).exists()


def uploader_may_delete(photo, *, mechanic, now=None):
    now = now or timezone.now()
    return (
        photo.taken_by_mechanic_id == mechanic.id
        and photo.source == WorkOrderPhoto.Source.MECHANIC
        and photo.created_at >= now - UPLOADER_DELETE_WINDOW
    )
