# =============================================================================
# === backend/apps/workorders/tests/test_mechanic_accounts.py ===
# =============================================================================
"""
13 Dec 2026 — mechanic phone + PIN login (patch_mechanic_accounts.py).

Covers the rules (phone, PIN, lockout), the owner endpoints (turn on,
reset PIN, turn off, tenant isolation), the mechanic endpoints (login,
dashboard, change PIN) and — the part that matters most — that a
mechanic token and an owner token can never be used for each other.

Fast password hasher on purpose: every activation/login hashes a PIN,
and the real PBKDF2 cost would make this file needlessly slow. The
rules being tested don't depend on which hasher runs.
"""
from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.hashers import check_password
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.authentication.models import CustomUser
from apps.organizations.models import Organization, OrganizationMembership
from apps.service.models import Customer, ServiceRecord, Vehicle

from ..mechanic_accounts import (LOGIN_FAILED_MESSAGE, MAX_FAILED_ATTEMPTS,
                                 PHONE_INVALID_MESSAGE, PHONE_TAKEN_MESSAGE,
                                 MechanicAccountError, activate_login,
                                 format_login_phone, generate_pin,
                                 is_weak_pin, normalize_login_phone,
                                 validate_new_pin)
from ..mechanic_email import build_pin_email_html, send_mechanic_pin_email
from ..models import Mechanic, MechanicAccount, WorkOrder, WorkOrderStage
from ..reports import mechanic_monthly_progress
from .test_workorders import WorkOrderAPITestBase

def _contains_value(data, needle):
    """True if any value anywhere in a response equals needle."""
    if isinstance(data, dict):
        return any(_contains_value(v, needle) for v in data.values())
    if isinstance(data, (list, tuple)):
        return any(_contains_value(v, needle) for v in data)
    return data == needle


FAST_HASHER = override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
SEND_PATH = "apps.workorders.mechanic_views.send_mechanic_pin_email"


class PhoneAndPinRuleTests(SimpleTestCase):

    def test_common_ways_of_typing_a_number_all_normalize_the_same(self):
        for raw in ["0812 3456 7890", "081234567890", "+62 812-3456-7890",
                    "62 812 3456 7890", "812 3456 7890", "(0812) 3456.7890"]:
            self.assertEqual(normalize_login_phone(raw), "6281234567890", raw)

    def test_invalid_numbers_are_refused_with_the_example_message(self):
        for raw in ["", "   ", "12345", "021 555 1234", "0812", "08123456789012345",
                    "0812-3456-78ab", "+1 202 555 0100", None]:
            with self.assertRaises(MechanicAccountError) as ctx:
                normalize_login_phone(raw)
            self.assertEqual(str(ctx.exception), PHONE_INVALID_MESSAGE)

    def test_format_for_display(self):
        self.assertEqual(format_login_phone("6281234567890"), "0812-3456-7890")
        self.assertEqual(format_login_phone("628123456789"), "0812-3456-789")
        self.assertEqual(format_login_phone(""), "")

    def test_weak_pins(self):
        for pin in ["000000", "111111", "123456", "234567", "987654", "654321"]:
            self.assertTrue(is_weak_pin(pin), pin)
        for pin in ["482913", "112233", "135790", "123457"]:
            self.assertFalse(is_weak_pin(pin), pin)

    def test_generated_pins_are_six_digits_and_never_weak(self):
        for _ in range(500):
            pin = generate_pin()
            self.assertRegex(pin, r"^\d{6}$")
            self.assertFalse(is_weak_pin(pin))

    def test_validate_new_pin(self):
        self.assertEqual(validate_new_pin(" 482913 "), "482913")
        for bad in ["12345", "1234567", "12a456", "", None, 482913, "123456"]:
            with self.assertRaises(MechanicAccountError):
                validate_new_pin(bad)


@FAST_HASHER
class MechanicLoginTestBase(WorkOrderAPITestBase):
    PHONE = "0812 3456 7890"

    def setUp(self):
        super().setUp()
        self.mechanic = Mechanic.objects.create(organization=self.org, name="Wiwi")

    def _activate(self, mechanic=None, phone=None, email="wiwi@test.id", sent=True):
        mechanic = mechanic or self.mechanic
        with patch(SEND_PATH, return_value=sent) as mock_send:
            resp = self.client.post(
                f"/api/mechanics/{mechanic.id}/login/",
                {"phone": phone or self.PHONE, "email": email}, format="json",
            )
        pin = mock_send.call_args[0][1] if mock_send.called else None
        return resp, pin

    def _mechanic_login(self, pin, phone=None, remember=True):
        return APIClient().post(
            "/api/mechanic-auth/login/",
            {"phone": phone or self.PHONE, "pin": pin, "remember": remember}, format="json",
        )

    def _mechanic_client(self, token):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        return client

    def _login_token(self, pin):
        resp = self._mechanic_login(pin)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        return resp.data["session"]["access"]


class OwnerActivationTests(MechanicLoginTestBase):

    def test_list_shows_no_login_before_activation(self):
        resp = self.client.get("/api/mechanics/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIsNone(resp.data["results"][0]["login"])

    def test_activate_creates_login_emails_pin_and_never_returns_it(self):
        resp, pin = self._activate()
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        self.assertTrue(resp.data["email_sent"])
        self.assertNotIn("dev_pin", resp.data)
        self.assertFalse(_contains_value(resp.data, pin))
        login = resp.data["mechanic"]["login"]
        self.assertEqual(login["phone"], "6281234567890")
        self.assertEqual(login["phone_display"], "0812-3456-7890")
        self.assertEqual(login["email"], "wiwi@test.id")
        self.assertTrue(login["is_active"])
        self.assertFalse(login["is_locked"])
        self.assertIsNotNone(login["pin_sent_at"])

        account = MechanicAccount.objects.get(mechanic=self.mechanic)
        self.assertEqual(account.organization, self.org)
        self.assertEqual(account.created_by, self.owner)
        self.assertNotEqual(account.pin_hash, pin)
        self.assertTrue(check_password(pin, account.pin_hash))

    def test_email_failure_is_reported_to_the_owner(self):
        resp, _ = self._activate(sent=False)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(resp.data["email_sent"])
        self.assertIn("GAGAL", resp.data["message"])
        self.assertNotIn("dev_pin", resp.data)  # DEBUG is off in tests

    @override_settings(DEBUG=True)
    def test_dev_pin_only_in_debug_when_email_not_sent(self):
        resp, pin = self._activate(sent=False)
        self.assertEqual(resp.data["dev_pin"], pin)
        resp, _ = self._activate(sent=True)
        self.assertNotIn("dev_pin", resp.data)

    def test_invalid_phone_is_a_clear_400(self):
        resp, _ = self._activate(phone="12345")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["message"], PHONE_INVALID_MESSAGE)
        self.assertFalse(MechanicAccount.objects.exists())

    def test_invalid_email_is_a_400(self):
        resp, _ = self._activate(email="bukan-email")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("email", resp.data["errors"])

    def test_phone_already_used_by_another_active_login_is_refused_even_in_another_shop(self):
        other_org = Organization.objects.create(name="Bengkel Lain", invoice_code="BL")
        other_mech = Mechanic.objects.create(organization=other_org, name="Ketut")
        activate_login(other_mech, phone="+62 812-3456-7890", email="k@test.id")
        resp, _ = self._activate()
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data["message"], PHONE_TAKEN_MESSAGE)

    def test_phone_of_a_turned_off_login_can_be_reused(self):
        other = Mechanic.objects.create(organization=self.org, name="Komang")
        resp, _ = self._activate(mechanic=other)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.client.delete(f"/api/mechanics/{other.id}/login/")
        resp, _ = self._activate()
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)

    def test_inactive_mechanic_cannot_get_a_login(self):
        self.mechanic.is_active = False
        self.mechanic.save()
        resp, _ = self._activate()
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_mechanic_of_another_shop_is_not_found(self):
        other_org = Organization.objects.create(name="Bengkel Lain", invoice_code="BL")
        other_mech = Mechanic.objects.create(organization=other_org, name="Ketut")
        resp, _ = self._activate(mechanic=other_mech)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        resp = self.client.post(f"/api/mechanics/{other_mech.id}/login/reset-pin/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        resp = self.client.delete(f"/api/mechanics/{other_mech.id}/login/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_activating_again_changes_phone_issues_new_pin_and_ends_old_sessions(self):
        _, pin1 = self._activate()
        token1 = self._login_token(pin1)
        resp, pin2 = self._activate(phone="0813 9876 1122", email="baru@test.id")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(MechanicAccount.objects.count(), 1)
        self.assertEqual(self._mechanic_client(token1).get("/api/mechanic/me/").status_code,
                         status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self._mechanic_login(pin2).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self._mechanic_login(pin2, phone="081398761122").status_code, status.HTTP_200_OK)

    def test_reset_pin_old_pin_and_sessions_stop_working(self):
        _, old_pin = self._activate()
        token = self._login_token(old_pin)
        with patch(SEND_PATH, return_value=True) as mock_send:
            resp = self.client.post(f"/api/mechanics/{self.mechanic.id}/login/reset-pin/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        new_pin = mock_send.call_args[0][1]
        self.assertEqual(mock_send.call_args[1]["reason"], "reset")
        self.assertEqual(self._mechanic_client(token).get("/api/mechanic/me/").status_code,
                         status.HTTP_401_UNAUTHORIZED)
        if new_pin != old_pin:
            self.assertEqual(self._mechanic_login(old_pin).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self._mechanic_login(new_pin).status_code, status.HTTP_200_OK)

    def test_reset_pin_without_a_login_is_a_400(self):
        resp = self.client.post(f"/api/mechanics/{self.mechanic.id}/login/reset-pin/")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_reset_pin_unlocks_a_locked_login(self):
        self._activate()
        MechanicAccount.objects.filter(mechanic=self.mechanic).update(
            failed_attempts=MAX_FAILED_ATTEMPTS, locked_until=timezone.now() + timedelta(minutes=10),
        )
        resp = self.client.get("/api/mechanics/")
        self.assertTrue(resp.data["results"][0]["login"]["is_locked"])
        with patch(SEND_PATH, return_value=True) as mock_send:
            self.client.post(f"/api/mechanics/{self.mechanic.id}/login/reset-pin/")
        self.assertEqual(self._mechanic_login(mock_send.call_args[0][1]).status_code, status.HTTP_200_OK)

    def test_turning_login_off_logs_the_mechanic_out(self):
        _, pin = self._activate()
        token = self._login_token(pin)
        resp = self.client.delete(f"/api/mechanics/{self.mechanic.id}/login/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(resp.data["mechanic"]["login"]["is_active"])
        self.assertEqual(self._mechanic_client(token).get("/api/mechanic/me/").status_code,
                         status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self._mechanic_login(pin).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_deactivating_the_mechanic_turns_the_login_off(self):
        _, pin = self._activate()
        token = self._login_token(pin)
        resp = self.client.put(f"/api/mechanics/{self.mechanic.id}/", {"is_active": False}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(resp.data["mechanic"]["login"]["is_active"])
        self.assertEqual(self._mechanic_client(token).get("/api/mechanic/me/").status_code,
                         status.HTTP_401_UNAUTHORIZED)
        # Re-activating the mechanic does NOT silently re-open the login.
        self.client.put(f"/api/mechanics/{self.mechanic.id}/", {"is_active": True}, format="json")
        self.assertEqual(self._mechanic_login(pin).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_put_cannot_write_the_login_field(self):
        self._activate()
        self.client.put(f"/api/mechanics/{self.mechanic.id}/", {"login": None, "name": "Wiwi S"}, format="json")
        self.assertTrue(MechanicAccount.objects.get(mechanic=self.mechanic).is_active)


class MechanicLoginFlowTests(MechanicLoginTestBase):

    def setUp(self):
        super().setUp()
        _, self.pin = self._activate()

    def test_login_with_any_phone_format(self):
        for phone in ["081234567890", "+62 812-3456-7890", "62 812 3456 7890"]:
            resp = self._mechanic_login(self.pin, phone=phone)
            self.assertEqual(resp.status_code, status.HTTP_200_OK, phone)
        session = resp.data["session"]
        self.assertEqual(session["mechanic_name"], "Wiwi")
        self.assertEqual(session["organization_name"], self.org.name)
        account = MechanicAccount.objects.get(mechanic=self.mechanic)
        self.assertIsNotNone(account.last_login_at)

    def test_wrong_pin_and_unknown_phone_get_the_same_answer(self):
        wrong = "000001" if self.pin != "000001" else "000002"
        a = self._mechanic_login(wrong)
        b = self._mechanic_login(self.pin, phone="0899 0000 1111")
        c = self._mechanic_login(self.pin, phone="12345")
        for resp in (a, b, c):
            self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)
            self.assertEqual(resp.data["message"], LOGIN_FAILED_MESSAGE)

    def test_missing_fields_are_a_400(self):
        resp = APIClient().post("/api/mechanic-auth/login/", {"phone": "", "pin": ""}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_five_wrong_pins_lock_the_login_for_fifteen_minutes(self):
        wrong = "000001" if self.pin != "000001" else "000002"
        for i in range(MAX_FAILED_ATTEMPTS - 1):
            self.assertEqual(self._mechanic_login(wrong).status_code, status.HTTP_401_UNAUTHORIZED, i)
        resp = self._mechanic_login(wrong)
        self.assertEqual(resp.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertGreater(resp.data["retry_after_seconds"], 14 * 60)
        self.assertIn("15 menit", resp.data["message"])
        # Locked: even the right PIN is not checked.
        self.assertEqual(self._mechanic_login(self.pin).status_code, status.HTTP_429_TOO_MANY_REQUESTS)

        # Lock over -> the right PIN works and the counter is cleared.
        MechanicAccount.objects.filter(mechanic=self.mechanic).update(
            locked_until=timezone.now() - timedelta(seconds=1),
        )
        self.assertEqual(self._mechanic_login(self.pin).status_code, status.HTTP_200_OK)
        account = MechanicAccount.objects.get(mechanic=self.mechanic)
        self.assertEqual(account.failed_attempts, 0)
        self.assertIsNone(account.locked_until)

    def test_a_correct_login_resets_the_failure_counter(self):
        wrong = "000001" if self.pin != "000001" else "000002"
        for _ in range(MAX_FAILED_ATTEMPTS - 1):
            self._mechanic_login(wrong)
        self._login_token(self.pin)
        for _ in range(MAX_FAILED_ATTEMPTS - 1):
            self.assertEqual(self._mechanic_login(wrong).status_code, status.HTTP_401_UNAUTHORIZED)

    def test_inactive_shop_cannot_log_in_or_keep_a_session(self):
        token = self._login_token(self.pin)
        Organization.objects.filter(id=self.org.id).update(is_active=False)
        self.assertEqual(self._mechanic_login(self.pin).status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self._mechanic_client(token).get("/api/mechanic/me/").status_code,
                         status.HTTP_401_UNAUTHORIZED)

    def test_remember_choice_sets_the_session_length(self):
        long_session = self._mechanic_login(self.pin, remember=True).data["session"]
        short_session = self._mechanic_login(self.pin, remember=False).data["session"]
        now = timezone.now()
        self.assertGreater(long_session["expires_at"], now + timedelta(days=29))
        self.assertLess(short_session["expires_at"], now + timedelta(hours=13))

    def test_a_stale_owner_token_on_the_phone_does_not_break_the_login_form(self):
        owner_token = str(RefreshToken.for_user(self.owner).access_token)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {owner_token}")
        resp = client.post("/api/mechanic-auth/login/", {"phone": self.PHONE, "pin": self.pin}, format="json")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)


class TokenSeparationTests(MechanicLoginTestBase):
    """A mechanic token is never an owner token, and vice versa."""

    def setUp(self):
        super().setUp()
        _, pin = self._activate()
        self.token = self._login_token(pin)

    def test_mechanic_token_is_refused_by_owner_endpoints(self):
        client = self._mechanic_client(self.token)
        for url in ["/api/mechanics/", "/api/work-orders/", "/api/auth/me/",
                    f"/api/mechanics/{self.mechanic.id}/", "/api/dashboard/summary/"]:
            self.assertEqual(client.get(url).status_code, status.HTTP_401_UNAUTHORIZED, url)
        resp = client.post(f"/api/mechanics/{self.mechanic.id}/login/reset-pin/")
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_mechanic_token_is_refused_by_the_customer_portal(self):
        resp = self._mechanic_client(self.token).get("/api/customer/work-orders/")
        self.assertIn(resp.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    def test_owner_token_is_refused_by_mechanic_endpoints(self):
        owner_token = str(RefreshToken.for_user(self.owner).access_token)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {owner_token}")
        self.assertEqual(client.get("/api/mechanic/me/").status_code, status.HTTP_401_UNAUTHORIZED)
        # force_authenticate'd owner session too.
        self.assertIn(self.client.get("/api/mechanic/me/").status_code,
                      (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    def test_no_token_and_garbage_token_are_401(self):
        self.assertEqual(APIClient().get("/api/mechanic/me/").status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self._mechanic_client("abc.def.ghi").get("/api/mechanic/me/").status_code,
                         status.HTTP_401_UNAUTHORIZED)


class MechanicDashboardTests(MechanicLoginTestBase):

    JOB_KEYS = {
        "id", "number", "status", "status_label", "plate_number", "vehicle_model",
        "is_responsible", "my_stages", "work_started_at", "created_at", "photo_count",
    }

    def setUp(self):
        super().setUp()
        _, pin = self._activate()
        self.me = self._mechanic_client(self._login_token(pin))
        self.other = Mechanic.objects.create(organization=self.org, name="Komang")

    def _wo(self, plate, status_="IN_PROGRESS", assigned_to=None):
        vehicle = Vehicle.objects.create(
            organization=self.org, customer=self.customer, plate_number=plate,
            manufacture_year=2020, vehicle_type="Mobil", model="Toyota Avanza",
        )
        wo = WorkOrder.objects.create(organization=self.org, vehicle=vehicle, assigned_to=assigned_to)
        if status_ != "OPEN":
            WorkOrder.objects.filter(pk=wo.pk).update(status=status_)
            wo.refresh_from_db()
        return wo

    def test_lists_only_my_active_jobs_once_and_only_safe_fields(self):
        mine = self._wo("B 1 AA", assigned_to=self.mechanic)
        staged = self._wo("B 2 BB", assigned_to=self.other)
        WorkOrderStage.objects.create(organization=self.org, work_order=staged, name="Bodi", sequence=1,
                                      assigned_to=self.mechanic)
        WorkOrderStage.objects.create(organization=self.org, work_order=staged, name="Cat", sequence=2,
                                      assigned_to=self.mechanic)
        self._wo("B 3 CC", assigned_to=self.other)                  # not mine
        self._wo("B 4 DD", status_="DONE", assigned_to=self.mechanic)     # finished
        self._wo("B 5 EE", status_="CANCELLED", assigned_to=self.mechanic)  # cancelled
        queued = self._wo("B 6 FF", status_="OPEN", assigned_to=self.mechanic)

        resp = self.me.get("/api/mechanic/me/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        plates = [j["plate_number"] for j in resp.data["jobs"]]
        self.assertEqual(sorted(plates), ["B 1 AA", "B 2 BB", "B 6 FF"])
        self.assertEqual(resp.data["counts"]["in_progress"], 3)
        for job in resp.data["jobs"]:
            self.assertEqual(set(job.keys()), self.JOB_KEYS)
        by_plate = {j["plate_number"]: j for j in resp.data["jobs"]}
        self.assertTrue(by_plate["B 1 AA"]["is_responsible"])
        self.assertFalse(by_plate["B 2 BB"]["is_responsible"])
        self.assertEqual(by_plate["B 2 BB"]["my_stages"], ["Bodi", "Cat"])
        self.assertEqual(by_plate["B 6 FF"]["status_label"], "Terbuka")
        self.assertEqual(by_plate["B 1 AA"]["id"], str(mine.id))
        self.assertEqual(by_plate["B 6 FF"]["id"], str(queued.id))

    def test_nothing_about_customers_or_money_in_the_payload(self):
        self._wo("B 1 AA", assigned_to=self.mechanic)
        self.customer.phone = "0811111111"
        self.customer.save()
        text = str(self.me.get("/api/mechanic/me/").data)
        self.assertNotIn(self.customer.name, text)
        self.assertNotIn("0811111111", text)

    def test_target_block_matches_the_owner_report(self):
        today = timezone.localdate()
        with patch("apps.workorders.mechanic_views.labor_revenue_for_mechanic",
                   return_value=Decimal("6240000")) as mock_rev:
            resp = self.me.get("/api/mechanic/me/")
        mock_rev.assert_called_once()
        self.assertEqual(mock_rev.call_args[1], {"year": today.year, "month": today.month})
        target = resp.data["target"]
        self.assertEqual(target["monthly_target"], Decimal("15000000"))
        self.assertEqual(target["labor_revenue"], Decimal("6240000"))
        self.assertEqual(round(target["percent_of_target"], 1), Decimal("41.6"))
        self.assertGreaterEqual(target["days_left"], 0)
        self.assertLessEqual(target["days_left"], 30)
        self.assertEqual(resp.data["mechanic"]["name"], "Wiwi")

    def test_done_this_month_counts_my_closed_jobs_this_month_only(self):
        def closed(plate, service_date, who):
            wo = self._wo(plate, status_="DONE", assigned_to=who)
            record = ServiceRecord.objects.create(
                organization=self.org, vehicle=wo.vehicle, service_date=service_date,
                odometer_km=1000, issue_description="Servis",
            )
            WorkOrder.objects.filter(pk=wo.pk).update(service_record=record)

        today = timezone.localdate()
        closed("B 7 AA", today, self.mechanic)
        closed("B 8 AA", today, self.other)
        closed("B 9 AA", date(today.year - 1, today.month, 1), self.mechanic)
        resp = self.me.get("/api/mechanic/me/")
        self.assertEqual(resp.data["counts"]["done_this_month"], 1)

    def test_owner_report_still_returns_the_same_shape(self):
        data = mechanic_monthly_progress(self.org)
        row = next(r for r in data["mechanics"] if r["mechanic_id"] == self.mechanic.id)
        self.assertEqual(set(row.keys()), {
            "mechanic_id", "mechanic_name", "monthly_target", "labor_revenue", "percent_of_target",
        })
        self.assertEqual(row["labor_revenue"], Decimal("0"))
        self.assertEqual(row["percent_of_target"], Decimal("0"))


class ChangePinTests(MechanicLoginTestBase):

    def setUp(self):
        super().setUp()
        _, self.pin = self._activate()
        self.token = self._login_token(self.pin)
        self.new_pin = "482913" if self.pin != "482913" else "582913"

    def _change(self, current, new, token=None):
        return self._mechanic_client(token or self.token).post(
            "/api/mechanic/change-pin/", {"current_pin": current, "new_pin": new}, format="json",
        )

    def test_change_pin_gives_this_phone_a_new_token_and_logs_others_out(self):
        other_phone_token = self._login_token(self.pin)
        resp = self._change(self.pin, self.new_pin)
        self.assertEqual(resp.status_code, status.HTTP_200_OK, resp.data)
        fresh = resp.data["session"]["access"]
        self.assertEqual(self._mechanic_client(fresh).get("/api/mechanic/me/").status_code, status.HTTP_200_OK)
        for old in (self.token, other_phone_token):
            self.assertEqual(self._mechanic_client(old).get("/api/mechanic/me/").status_code,
                             status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self._mechanic_login(self.new_pin).status_code, status.HTTP_200_OK)

    def test_weak_or_malformed_new_pin_is_refused(self):
        for bad in ["123456", "111111", "12345", "abcdef"]:
            resp = self._change(self.pin, bad)
            self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST, bad)

    def test_same_pin_is_refused(self):
        resp = self._change(self.pin, self.pin)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_wrong_current_pin_counts_toward_the_lock(self):
        wrong = "000001" if self.pin != "000001" else "000002"
        for _ in range(MAX_FAILED_ATTEMPTS - 1):
            resp = self._change(wrong, self.new_pin)
            self.assertEqual(resp.data["message"], "PIN lama salah.")
        resp = self._change(wrong, self.new_pin)
        self.assertIn("dikunci", resp.data["message"])
        account = MechanicAccount.objects.get(mechanic=self.mechanic)
        self.assertTrue(account.is_locked())
        self.assertEqual(self._mechanic_login(self.pin).status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        resp = self._change(self.pin, self.new_pin)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Coba lagi", resp.data["message"])


@FAST_HASHER
class MechanicPinEmailTests(TestCase):

    def setUp(self):
        self.org = Organization.objects.create(name="Bengkel <Maju>", invoice_code="BM")
        self.mechanic = Mechanic.objects.create(organization=self.org, name="<b>Wiwi</b>")
        self.account, self.pin = activate_login(self.mechanic, phone="081234567890", email="wiwi@test.id")

    @override_settings(RESEND_API_KEY="")
    def test_not_sent_without_an_api_key(self):
        self.assertFalse(send_mechanic_pin_email(self.account, self.pin))

    @override_settings(RESEND_API_KEY="re_test", FRONTEND_BASE_URL="https://arthasee.com")
    @patch("resend.Emails.send")
    def test_sent_with_pin_phone_and_login_link(self, mock_send):
        self.assertTrue(send_mechanic_pin_email(self.account, self.pin))
        msg = mock_send.call_args[0][0]
        self.assertEqual(msg["to"], ["wiwi@test.id"])
        self.assertIn(f"{self.pin[:3]} {self.pin[3:]}", msg["html"])
        self.assertIn("0812-3456-7890", msg["html"])
        self.assertIn("https://arthasee.com/mekanik/login", msg["html"])

    @override_settings(RESEND_API_KEY="re_test")
    @patch("resend.Emails.send", side_effect=Exception("Resend down"))
    def test_provider_failure_returns_false(self, _mock):
        self.assertFalse(send_mechanic_pin_email(self.account, self.pin))

    def test_names_are_escaped(self):
        html = build_pin_email_html(self.account, self.pin)
        self.assertNotIn("<b>Wiwi</b>", html)
        self.assertIn("&lt;b&gt;Wiwi&lt;/b&gt;", html)
        self.assertIn("Bengkel &lt;Maju&gt;", html)
