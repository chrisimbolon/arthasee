# =============================================================================
# === backend/apps/workorders/tests/test_wo_photos.py ===
# =============================================================================
"""
13 Dec 2026 — Work Order photos (patch_wo_photos.py).

Real images go through the real Pillow pipeline here (small ones, so
it's quick). Files are written to a throw-away MEDIA_ROOT that is
deleted afterwards — nothing touches your real media folder.
"""
import io
import shutil
import tempfile
import zipfile
from datetime import timedelta
from unittest.mock import patch

from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings
from django.utils import timezone
from PIL import Image
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.organizations.models import Organization
from apps.service.models import Customer, Vehicle

from .. import photos as P
from ..models import Mechanic, WorkOrder, WorkOrderPhoto, WorkOrderPhotoLink, WorkOrderStage
from ..photo_images import MSG_NOT_IMAGE, process_photo
from ..qr import QRTooLong, qr_matrix
from .test_mechanic_accounts import MechanicLoginTestBase

MEDIA = tempfile.mkdtemp(prefix="arthasee-test-media-")


def jpeg_bytes(w=800, h=600, orientation=None, gps=False):
    img = Image.new("RGB", (w, h), (180, 60, 30))
    for x in range(0, w, 40):                      # some detail, not a flat colour
        img.paste((40, 90, 160), (x, 0, x + 20, h))
    exif = Image.Exif()
    if orientation:
        exif[0x0112] = orientation
    if gps:
        exif[0x8825] = {1: "S", 2: (1.0, 2.0, 3.0)}
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85, exif=exif.tobytes())
    return buf.getvalue()


def upload(name="foto.jpg", data=None, **kw):
    return SimpleUploadedFile(name, data if data is not None else jpeg_bytes(**kw), content_type="image/jpeg")


class QrAndSigningTests(SimpleTestCase):

    def test_qr_matrix_is_square_and_sized_by_version(self):
        rows = qr_matrix("https://arthasee.com/foto?t=" + "a" * 56)
        self.assertEqual(len(rows), len(rows[0]))
        self.assertIn(len(rows), {37, 41})           # version 5 or 6
        self.assertTrue(all(set(r) <= {"0", "1"} for r in rows))
        # the three finder patterns: 7x7 dark ring corners
        for r, c in ((0, 0), (0, len(rows) - 7), (len(rows) - 7, 0)):
            self.assertEqual(rows[r][c:c + 7], "1111111")

    def test_qr_known_output_is_stable(self):
        # Pinned: decoded with OpenCV when this encoder was written.
        rows = qr_matrix("ARTHASEE")
        self.assertEqual(len(rows), 21)
        self.assertEqual(rows[0], "111111100110001111111")
        self.assertEqual(rows[8], "101010100100100010010")   # format info, mask chosen

    def test_qr_too_long(self):
        with self.assertRaises(QRTooLong):
            qr_matrix("x" * 300)


@override_settings(MEDIA_ROOT=MEDIA)
class PhotoTestBase(MechanicLoginTestBase):

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA, ignore_errors=True)

    def setUp(self):
        super().setUp()
        self.wo = WorkOrder.objects.create(organization=self.org, vehicle=self.vehicle, assigned_to=self.mechanic)
        WorkOrder.objects.filter(pk=self.wo.pk).update(status="IN_PROGRESS")
        self.wo.refresh_from_db()

    def _owner_upload(self, stage="BEFORE", wo=None, **kw):
        wo = wo or self.wo
        return self.client.post(
            f"/api/work-orders/{wo.id}/photos/",
            {"image": upload(**kw), "stage": stage, "caption": "Tampak depan"}, format="multipart",
        )


class OwnerPhotoTests(PhotoTestBase):

    def test_upload_is_processed_stored_and_tied_to_the_wo_vehicle(self):
        resp = self._owner_upload(w=2000, h=1500, orientation=6, gps=True)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        item = resp.data["photo"]
        self.assertEqual(item["stage_label"], "Sebelum")
        self.assertEqual((item["width"], item["height"]), (1200, 1600))   # turned upright, max 1600
        self.assertEqual(item["taken_by"], self.owner.full_name)
        photo = WorkOrderPhoto.objects.get(pk=item["id"])
        self.assertEqual(photo.vehicle, self.vehicle)
        self.assertEqual(photo.organization, self.org)
        self.assertEqual(photo.source, WorkOrderPhoto.Source.OWNER)
        self.assertTrue(photo.image.name.startswith(f"private/wo-photos/{self.org.id}/{self.wo.id}/"))
        with default_storage.open(photo.image.name, "rb") as fh:
            stored = Image.open(fh)
            stored.load()
            self.assertEqual(stored.format, "WEBP")
            self.assertFalse(stored.getexif())          # GPS/EXIF gone
        with default_storage.open(photo.thumbnail.name, "rb") as fh:
            self.assertEqual(max(Image.open(fh).size), 400)
        for key in ("thumb_url", "full_url", "download_url"):
            self.assertTrue(item[key].startswith(f"/api/work-order-photos/{photo.id}/"))
        self.assertNotIn("private/", str(resp.data))

    def test_list_counts_by_stage(self):
        self._owner_upload("BEFORE")
        self._owner_upload("FINDING")
        self._owner_upload("FINDING")
        resp = self.client.get(f"/api/work-orders/{self.wo.id}/photos/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["counts"], {"BEFORE": 1, "FINDING": 2, "AFTER": 0})
        self.assertEqual(len(resp.data["photos"]), 3)
        self.assertGreater(resp.data["total_bytes"], 0)
        self.assertEqual(resp.data["work_order"]["plate_number"], self.vehicle.plate_number)

    def test_bad_uploads_are_refused_and_store_nothing(self):
        self.assertEqual(self._owner_upload(stage="LAINNYA").status_code, status.HTTP_400_BAD_REQUEST)
        resp = self.client.post(f"/api/work-orders/{self.wo.id}/photos/", {"stage": "BEFORE"}, format="multipart")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        resp = self.client.post(
            f"/api/work-orders/{self.wo.id}/photos/",
            {"image": upload(data=b"bukan foto"), "stage": "BEFORE"}, format="multipart",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["message"], MSG_NOT_IMAGE)
        self.assertFalse(WorkOrderPhoto.objects.exists())

    def test_limit_per_work_order(self):
        with patch("apps.workorders.photos.MAX_PHOTOS_PER_WO", 2):
            self.assertEqual(self._owner_upload().status_code, status.HTTP_201_CREATED)
            self.assertEqual(self._owner_upload().status_code, status.HTTP_201_CREATED)
            resp = self._owner_upload()
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(WorkOrderPhoto.objects.count(), 2)

    def test_cancelled_work_order_takes_no_photos(self):
        WorkOrder.objects.filter(pk=self.wo.pk).update(status="CANCELLED")
        self.assertEqual(self._owner_upload().status_code, status.HTTP_400_BAD_REQUEST)

    def test_closed_work_order_still_accepts_owner_photos(self):
        WorkOrder.objects.filter(pk=self.wo.pk).update(status="DONE")
        self.assertEqual(self._owner_upload().status_code, status.HTTP_201_CREATED)

    def test_owner_can_name_the_mechanic_who_took_it(self):
        resp = self.client.post(
            f"/api/work-orders/{self.wo.id}/photos/",
            {"image": upload(), "stage": "AFTER", "taken_by_mechanic": str(self.mechanic.id)}, format="multipart",
        )
        self.assertEqual(resp.data["photo"]["taken_by"], "Wiwi")
        other_org = Organization.objects.create(name="Lain", invoice_code="LN")
        stranger = Mechanic.objects.create(organization=other_org, name="Asing")
        resp = self.client.post(
            f"/api/work-orders/{self.wo.id}/photos/",
            {"image": upload(), "stage": "AFTER", "taken_by_mechanic": str(stranger.id)}, format="multipart",
        )
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_edit_and_delete(self):
        photo_id = self._owner_upload().data["photo"]["id"]
        resp = self.client.patch(f"/api/work-order-photos/{photo_id}/",
                                 {"stage": "AFTER", "caption": "Sesudah ganti"}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["photo"]["stage"], "AFTER")
        self.assertEqual(self.client.patch(f"/api/work-order-photos/{photo_id}/", {"stage": "X"},
                                           format="json").status_code, status.HTTP_400_BAD_REQUEST)
        photo = WorkOrderPhoto.objects.get(pk=photo_id)
        names = [photo.image.name, photo.thumbnail.name]
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.delete(f"/api/work-order-photos/{photo_id}/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(WorkOrderPhoto.objects.filter(pk=photo_id).exists())
        for name in names:
            self.assertFalse(default_storage.exists(name))

    def test_another_shop_cannot_see_or_touch_photos(self):
        photo_id = self._owner_upload().data["photo"]["id"]
        other_org = Organization.objects.create(name="Lain", invoice_code="LN")
        other_cust = Customer.objects.create(organization=other_org, name="X")
        other_vehicle = Vehicle.objects.create(organization=other_org, customer=other_cust, plate_number="B 9 ZZ",
                                               manufacture_year=2020, vehicle_type="Mobil", model="X")
        other_wo = WorkOrder.objects.create(organization=other_org, vehicle=other_vehicle)
        self.assertEqual(self.client.get(f"/api/work-orders/{other_wo.id}/photos/").status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(self._owner_upload(wo=other_wo).status_code, status.HTTP_404_NOT_FOUND)
        from apps.authentication.models import CustomUser
        from apps.organizations.models import OrganizationMembership
        stranger = CustomUser.objects.create_user(email="s@test.id", password="x12345678", full_name="S")
        OrganizationMembership.objects.create(organization=other_org, user=stranger, role="owner", is_active=True)
        client = APIClient()
        client.force_authenticate(user=stranger)
        self.assertEqual(client.patch(f"/api/work-order-photos/{photo_id}/", {"caption": "x"}, format="json").status_code,
                         status.HTTP_404_NOT_FOUND)
        self.assertEqual(client.delete(f"/api/work-order-photos/{photo_id}/").status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(client.get(f"/api/work-orders/{self.wo.id}/photos/zip/").status_code, status.HTTP_404_NOT_FOUND)

    def test_zip_download(self):
        self._owner_upload("BEFORE")
        self._owner_upload("AFTER")
        resp = self.client.get(f"/api/work-orders/{self.wo.id}/photos/zip/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp["Content-Type"], "application/zip")
        names = zipfile.ZipFile(io.BytesIO(resp.content)).namelist()
        self.assertEqual(len(names), 2)
        self.assertEqual(len(set(names)), 2)
        self.assertTrue(all(n.endswith(".webp") for n in names))

    def test_zip_of_an_empty_work_order_is_404(self):
        self.assertEqual(self.client.get(f"/api/work-orders/{self.wo.id}/photos/zip/").status_code,
                         status.HTTP_404_NOT_FOUND)

    def test_vehicle_folders_one_per_visit_with_photos(self):
        self._owner_upload("BEFORE")
        self._owner_upload("FINDING")
        WorkOrder.objects.filter(pk=self.wo.pk).update(status="DONE")
        second = WorkOrder.objects.create(organization=self.org, vehicle=self.vehicle)   # no photos
        resp = self.client.get(f"/api/vehicles/{self.vehicle.id}/photo-folders/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["folders"]), 1)
        folder = resp.data["folders"][0]
        self.assertEqual(folder["id"], str(self.wo.id))
        self.assertEqual(folder["photo_count"], 2)
        self.assertEqual(folder["counts"], {"BEFORE": 1, "FINDING": 1, "AFTER": 0})
        self.assertEqual(folder["mechanic_name"], "Wiwi")
        self.assertTrue(folder["cover_thumb_url"].startswith("/api/work-order-photos/"))
        self.assertNotEqual(folder["id"], str(second.id))


class PhotoFileTests(PhotoTestBase):

    def setUp(self):
        super().setUp()
        self.item = self._owner_upload().data["photo"]
        self.anon = APIClient()

    def test_signed_url_serves_the_webp_without_login(self):
        for key, edge in (("thumb_url", 400), ("full_url", 800)):
            resp = self.anon.get(self.item[key])
            self.assertEqual(resp.status_code, status.HTTP_200_OK, key)
            self.assertEqual(resp["Content-Type"], "image/webp")
            self.assertEqual(resp["X-Content-Type-Options"], "nosniff")
            self.assertIn("private", resp["Cache-Control"])
            body = b"".join(resp.streaming_content)
            self.assertEqual(max(Image.open(io.BytesIO(body)).size), edge)

    def test_download_url_is_an_attachment(self):
        resp = self.anon.get(self.item["download_url"])
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("attachment;", resp["Content-Disposition"])
        self.assertIn(".webp", resp["Content-Disposition"])

    def test_tampered_swapped_or_expired_urls_are_refused(self):
        url = self.item["thumb_url"]
        self.assertEqual(self.anon.get(url[:-3] + "abc").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.anon.get(url.replace("/thumb/", "/full/")).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.anon.get(url.split("?")[0]).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.anon.get(self.item["full_url"] + "&dl=1").status_code, status.HTTP_403_FORBIDDEN)
        photo = WorkOrderPhoto.objects.get(pk=self.item["id"])
        old = P.file_url(photo, "thumb", now=timezone.now().timestamp() - 3 * 3600)
        self.assertEqual(self.anon.get(old).status_code, status.HTTP_403_FORBIDDEN)

    def test_same_url_within_the_hour_for_browser_caching(self):
        photo = WorkOrderPhoto.objects.get(pk=self.item["id"])
        base = (int(timezone.now().timestamp()) // 3600) * 3600
        self.assertEqual(P.file_url(photo, "thumb", now=base + 5), P.file_url(photo, "thumb", now=base + 3500))

    def test_deleted_photo_url_is_404(self):
        url = self.item["thumb_url"]
        with self.captureOnCommitCallbacks(execute=True):
            self.client.delete(f"/api/work-order-photos/{self.item['id']}/")
        self.assertEqual(self.anon.get(url).status_code, status.HTTP_404_NOT_FOUND)


class QrLinkTests(PhotoTestBase):

    def setUp(self):
        super().setUp()
        self.anon = APIClient()

    def _link(self, regenerate=False):
        resp = self.client.post(f"/api/work-orders/{self.wo.id}/photo-link/", {"regenerate": regenerate}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        return resp.data["link"]

    def _token(self, link):
        return link["url"].split("t=")[1]

    def _qr_upload(self, token, mechanic=None, stage="FINDING"):
        return self.anon.post(
            f"/api/photo-upload/{token}/",
            {"image": upload(), "stage": stage, "mechanic": str((mechanic or self.mechanic).id)}, format="multipart",
        )

    def test_link_is_stable_until_regenerated(self):
        self.assertIsNone(self.client.get(f"/api/work-orders/{self.wo.id}/photo-link/").data["link"])
        first = self._link()
        self.assertIn("/foto?t=", first["url"])
        self.assertEqual(len(first["qr"]), len(first["qr"][0]))
        self.assertEqual(self._link()["id"], first["id"])
        self.assertEqual(self.client.get(f"/api/work-orders/{self.wo.id}/photo-link/").data["link"]["id"], first["id"])
        second = self._link(regenerate=True)
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(self.anon.get(f"/api/photo-upload/{self._token(first)}/").status_code, status.HTTP_410_GONE)
        self.assertEqual(self.anon.get(f"/api/photo-upload/{self._token(second)}/").status_code, status.HTTP_200_OK)
        self.assertEqual(WorkOrderPhotoLink.objects.filter(work_order=self.wo, is_revoked=False).count(), 1)

    def test_no_new_link_for_a_finished_work_order(self):
        WorkOrder.objects.filter(pk=self.wo.pk).update(status="DONE")
        resp = self.client.post(f"/api/work-orders/{self.wo.id}/photo-link/", {}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_public_page_shows_only_safe_details_and_assigned_mechanic_first(self):
        Mechanic.objects.create(organization=self.org, name="Agus")
        token = self._token(self._link())
        resp = self.anon.get(f"/api/photo-upload/{token}/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["work_order"]["plate_number"], self.vehicle.plate_number)
        self.assertEqual(resp.data["mechanics"][0]["name"], "Wiwi")
        self.assertTrue(resp.data["mechanics"][0]["assigned"])
        self.assertFalse(resp.data["mechanics"][1]["assigned"])
        text = str(resp.data)
        self.assertNotIn(self.customer.name, text)
        self.assertNotIn("photos", resp.data)

    def test_garbage_and_forged_tokens(self):
        link = self._link()
        token = self._token(link)
        forged = token[:32] + ("0" * 24 if token[32:] != "0" * 24 else "1" * 24)
        for bad in ["abc", "x" * 56, forged]:
            self.assertEqual(self.anon.get(f"/api/photo-upload/{bad}/").status_code, status.HTTP_404_NOT_FOUND, bad)

    def test_upload_through_qr_and_undo_within_ten_minutes(self):
        link = self._link()
        token = self._token(link)
        self.assertEqual(self.anon.post(f"/api/photo-upload/{token}/", {"image": upload(), "stage": "BEFORE"},
                                        format="multipart").status_code, status.HTTP_400_BAD_REQUEST)  # no name
        resp = self._qr_upload(token)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        item = resp.data["photo"]
        self.assertNotIn("download_url", item)
        photo = WorkOrderPhoto.objects.get(pk=item["id"])
        self.assertEqual(photo.source, WorkOrderPhoto.Source.QR)
        self.assertEqual(photo.taken_by_mechanic, self.mechanic)
        self.assertEqual(photo.vehicle, self.vehicle)
        self.assertEqual(WorkOrderPhotoLink.objects.get(pk=link["id"]).upload_count, 1)

        url = f"/api/photo-upload/{token}/photos/{photo.id}/"
        self.assertEqual(self.anon.delete(url).status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.anon.delete(url + "?k=1.abc").status_code, status.HTTP_403_FORBIDDEN)
        old_key = P.delete_key(photo, now=timezone.now().timestamp() - 11 * 60)
        self.assertEqual(self.anon.delete(f"{url}?k={old_key}").status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self.anon.delete(f"{url}?k={item['delete_key']}").status_code, status.HTTP_200_OK)

    def test_qr_cannot_delete_owner_photos(self):
        token = self._token(self._link())
        owner_photo = WorkOrderPhoto.objects.get(pk=self._owner_upload().data["photo"]["id"])
        key = P.delete_key(owner_photo)
        resp = self.anon.delete(f"/api/photo-upload/{token}/photos/{owner_photo.id}/?k={key}")
        self.assertEqual(resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_mechanic_from_another_shop_or_inactive_is_refused(self):
        token = self._token(self._link())
        other_org = Organization.objects.create(name="Lain", invoice_code="LN")
        self.assertEqual(self._qr_upload(token, Mechanic.objects.create(organization=other_org, name="X")).status_code,
                         status.HTTP_400_BAD_REQUEST)
        gone = Mechanic.objects.create(organization=self.org, name="Keluar", is_active=False)
        self.assertEqual(self._qr_upload(token, gone).status_code, status.HTTP_400_BAD_REQUEST)

    def test_closing_the_work_order_ends_the_qr(self):
        token = self._token(self._link())
        WorkOrder.objects.filter(pk=self.wo.pk).update(status="DONE")
        self.assertEqual(self.anon.get(f"/api/photo-upload/{token}/").status_code, status.HTTP_410_GONE)
        self.assertEqual(self._qr_upload(token).status_code, status.HTTP_410_GONE)
        link = self.client.get(f"/api/work-orders/{self.wo.id}/photo-link/").data["link"]
        self.assertFalse(link["is_usable"])


class MechanicPhotoTests(PhotoTestBase):

    def setUp(self):
        super().setUp()
        _, pin = self._activate()
        self.me = self._mechanic_client(self._login_token(pin))

    def _upload(self, wo=None, stage="AFTER"):
        return self.me.post(f"/api/mechanic/work-orders/{(wo or self.wo).id}/photos/",
                            {"image": upload(), "stage": stage}, format="multipart")

    def test_assigned_mechanic_uploads_and_sees_the_wo_photos(self):
        resp = self._upload()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED, resp.data)
        self.assertTrue(resp.data["photo"]["can_delete"])
        photo = WorkOrderPhoto.objects.get(pk=resp.data["photo"]["id"])
        self.assertEqual(photo.source, WorkOrderPhoto.Source.MECHANIC)
        self.assertEqual(photo.taken_by_mechanic, self.mechanic)
        self._owner_upload()
        resp = self.me.get(f"/api/mechanic/work-orders/{self.wo.id}/photos/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(resp.data["photos"]), 2)
        flags = sorted(p["can_delete"] for p in resp.data["photos"])
        self.assertEqual(flags, [False, True])
        self.assertTrue(all("download_url" not in p for p in resp.data["photos"]))
        dash = self.me.get("/api/mechanic/me/").data
        self.assertEqual(dash["jobs"][0]["photo_count"], 2)

    def test_stage_assigned_mechanic_has_access_unassigned_does_not(self):
        other = Mechanic.objects.create(organization=self.org, name="Komang")
        vehicle = Vehicle.objects.create(organization=self.org, customer=self.customer, plate_number="B 77 CC",
                                         manufacture_year=2020, vehicle_type="Mobil", model="Honda Jazz")
        staged = WorkOrder.objects.create(organization=self.org, vehicle=vehicle, assigned_to=other)
        self.assertEqual(self._upload(staged).status_code, status.HTTP_404_NOT_FOUND)
        WorkOrderStage.objects.create(organization=self.org, work_order=staged, name="Cat", sequence=1,
                                      assigned_to=self.mechanic)
        self.assertEqual(self._upload(staged).status_code, status.HTTP_201_CREATED)

    def test_finished_work_order_is_closed_to_the_mechanic(self):
        WorkOrder.objects.filter(pk=self.wo.pk).update(status="DONE")
        self.assertEqual(self.me.get(f"/api/mechanic/work-orders/{self.wo.id}/photos/").status_code,
                         status.HTTP_404_NOT_FOUND)
        self.assertEqual(self._upload().status_code, status.HTTP_404_NOT_FOUND)

    def test_own_photo_deletable_for_ten_minutes_only(self):
        first = self._upload().data["photo"]["id"]
        self.assertEqual(self.me.delete(f"/api/mechanic/work-order-photos/{first}/").status_code, status.HTTP_200_OK)
        second = self._upload().data["photo"]["id"]
        WorkOrderPhoto.objects.filter(pk=second).update(created_at=timezone.now() - timedelta(minutes=11))
        self.assertEqual(self.me.delete(f"/api/mechanic/work-order-photos/{second}/").status_code,
                         status.HTTP_403_FORBIDDEN)
        owner_photo = self._owner_upload().data["photo"]["id"]
        self.assertEqual(self.me.delete(f"/api/mechanic/work-order-photos/{owner_photo}/").status_code,
                         status.HTTP_403_FORBIDDEN)

    def test_tokens_do_not_cross(self):
        owner_token = str(RefreshToken.for_user(self.owner).access_token)
        owner_bearer = APIClient()
        owner_bearer.credentials(HTTP_AUTHORIZATION=f"Bearer {owner_token}")
        self.assertEqual(owner_bearer.get(f"/api/mechanic/work-orders/{self.wo.id}/photos/").status_code,
                         status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.me.get(f"/api/work-orders/{self.wo.id}/photos/").status_code,
                         status.HTTP_401_UNAUTHORIZED)


@override_settings(MEDIA_ROOT=MEDIA)
class ProcessPhotoTests(SimpleTestCase):

    def test_small_upright_photo_keeps_its_size(self):
        result = process_photo(io.BytesIO(jpeg_bytes(800, 600)))
        self.assertEqual((result.width, result.height), (800, 600))
        self.assertLess(len(result.thumb), len(result.full))
