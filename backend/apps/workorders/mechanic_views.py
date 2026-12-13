# =============================================================================
# === backend/apps/workorders/mechanic_views.py ===
# =============================================================================
"""
Mechanic login (13 Dec 2026) — two kinds of endpoint, kept apart:

OWNER side (normal owner login, TenantScopedAPIView — only mechanics of
the owner's own shop can be found):
    POST   /api/mechanics/<id>/login/            turn on / change phone+email, emails a NEW PIN
    DELETE /api/mechanics/<id>/login/            turn the login off (logs the mechanic out)
    POST   /api/mechanics/<id>/login/reset-pin/  emails a new PIN, unlocks, logs out old sessions

MECHANIC side (mechanic token only — MechanicJWTAuthentication; an owner
or customer token gets 401 here, and a mechanic token gets 401 on every
owner endpoint):
    POST /api/mechanic-auth/login/   No. HP + PIN -> token
    GET  /api/mechanic/me/           everything the mechanic dashboard shows
    POST /api/mechanic/change-pin/   mechanic picks their own PIN

What a mechanic can see is decided HERE, field by field, not by reusing
owner serializers: their own name, target and progress, and for the
Work Orders assigned to them only the WO number, status, plate and
vehicle model. No prices or totals, no customer name or phone, nothing
about other mechanics.
"""
import calendar

from django.conf import settings
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.views import TenantScopedAPIView

from .mechanic_accounts import (LOGIN_FAILED_MESSAGE, MechanicAccountError,
                                activate_login, authenticate_pin, change_pin,
                                deactivate_login, reset_pin)
from .mechanic_auth import (IsMechanicAuthenticated, MechanicJWTAuthentication,
                            generate_mechanic_access_token, token_remembered)
from .mechanic_email import (REASON_ACTIVATED, REASON_RESET,
                             send_mechanic_pin_email)
from .models import Mechanic, MechanicAccount, WorkOrder, WorkOrderStage
from .reports import labor_revenue_for_mechanic, percent_of_target
from .serializers import MechanicLoginInputSerializer, MechanicSerializer

ACTIVE_WO_STATUSES = ("OPEN", "IN_PROGRESS", "QC")
STATUS_LABELS = dict(WorkOrder.STATUS_CHOICES)
MAX_JOBS_SHOWN = 50


def _pin_response(mechanic, *, email_sent, pin, message_sent, http_status=status.HTTP_200_OK):
    mechanic = Mechanic.objects.select_related("login_account").get(pk=mechanic.pk)
    body = {
        "success": True,
        "mechanic": MechanicSerializer(mechanic).data,
        "email_sent": email_sent,
        "message": message_sent if email_sent else (
            "Login aktif, tapi email PIN GAGAL terkirim. Periksa alamat email, "
            "lalu tekan \"Kirim ulang PIN\"."
        ),
    }
    # Local development only — no email provider there, so without this
    # the owner could never learn the PIN to try the login. Same idea as
    # the customer portal's dev_token. Never present when DEBUG is off.
    if settings.DEBUG and not email_sent:
        body["dev_pin"] = pin
    return Response(body, status=http_status)


# -- owner side ---------------------------------------------------------------

class MechanicLoginView(TenantScopedAPIView):
    model = Mechanic

    def post(self, request, pk):
        mechanic = self.get_object(pk)
        serializer = MechanicLoginInputSerializer(data=request.data)
        if not serializer.is_valid():
            return Response({"success": False, "errors": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)
        try:
            account, pin = activate_login(
                mechanic,
                phone=serializer.validated_data["phone"],
                email=serializer.validated_data["email"],
                created_by=request.user,
            )
        except MechanicAccountError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        email_sent = send_mechanic_pin_email(account, pin, reason=REASON_ACTIVATED)
        return _pin_response(
            mechanic, email_sent=email_sent, pin=pin,
            message_sent=f"Login aktif. PIN sudah dikirim ke {account.email}.",
        )

    def delete(self, request, pk):
        mechanic = self.get_object(pk)
        account = MechanicAccount.objects.filter(mechanic=mechanic).first()
        if account is not None:
            deactivate_login(account)
        mechanic = Mechanic.objects.select_related("login_account").get(pk=mechanic.pk)
        return Response({
            "success": True,
            "mechanic": MechanicSerializer(mechanic).data,
            "message": "Login mekanik dimatikan.",
        })


class MechanicLoginResetPinView(TenantScopedAPIView):
    model = Mechanic

    def post(self, request, pk):
        mechanic = self.get_object(pk)
        account = MechanicAccount.objects.filter(mechanic=mechanic).first()
        if account is None:
            return Response(
                {"success": False, "message": "Mekanik ini belum punya akun login."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            pin = reset_pin(account)
        except MechanicAccountError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        email_sent = send_mechanic_pin_email(account, pin, reason=REASON_RESET)
        return _pin_response(
            mechanic, email_sent=email_sent, pin=pin,
            message_sent=f"PIN baru sudah dikirim ke {account.email}.",
        )


# -- mechanic side ------------------------------------------------------------

def _session_body(account, token, expires_at):
    return {
        "access":            token,
        "expires_at":        expires_at,
        "mechanic_name":     account.mechanic.name,
        "organization_name": account.organization.name,
    }


class MechanicAuthLoginView(APIView):
    # authentication_classes = [] on purpose: a stale owner/customer
    # token left on the phone must not turn the login form into a 401.
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        phone = request.data.get("phone", "")
        pin = request.data.get("pin", "")
        remember = request.data.get("remember", True) not in (False, "false", "0", 0)
        if not str(phone).strip() or not str(pin).strip():
            return Response(
                {"success": False, "message": "Isi No. HP dan PIN."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        result = authenticate_pin(phone, str(pin).strip())
        if result.locked_seconds:
            minutes = max(1, (result.locked_seconds + 59) // 60)
            return Response(
                {
                    "success": False,
                    "message": f"Terlalu banyak PIN salah. Coba lagi dalam {minutes} menit.",
                    "retry_after_seconds": result.locked_seconds,
                },
                status=status.HTTP_429_TOO_MANY_REQUESTS,
                headers={"Retry-After": str(result.locked_seconds)},
            )
        if not result.ok:
            return Response(
                {"success": False, "message": LOGIN_FAILED_MESSAGE},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        token, expires_at = generate_mechanic_access_token(result.account, remember=remember)
        return Response({"success": True, "session": _session_body(result.account, token, expires_at)})


class MechanicMeView(APIView):
    authentication_classes = [MechanicJWTAuthentication]
    permission_classes = [IsMechanicAuthenticated]

    def get(self, request):
        account = request.user
        mechanic = account.mechanic
        org = account.organization

        today = timezone.localdate()
        year, month = today.year, today.month
        last_day = calendar.monthrange(year, month)[1]

        labor = labor_revenue_for_mechanic(org, mechanic, year=year, month=month)
        target = mechanic.monthly_target

        mine = WorkOrder.objects.filter(organization=org)
        done_this_month = mine.filter(
            assigned_to=mechanic, status="DONE",
            service_record__service_date__year=year,
            service_record__service_date__month=month,
        ).count()

        # "Assigned to me" = responsible for the whole job, OR assigned
        # to one of its stages (heavy, multi-phase jobs).
        # A subquery, not a join, so a WO with several of my stages is
        # still listed once (no DISTINCT needed).
        my_stage_wo_ids = WorkOrderStage.objects.filter(
            organization=org, assigned_to=mechanic,
        ).values("work_order_id")
        active = (
            mine.filter(status__in=ACTIVE_WO_STATUSES)
            .filter(Q(assigned_to=mechanic) | Q(id__in=my_stage_wo_ids))
            .select_related("vehicle")
            .annotate(photo_count=Count("photos"))
            .order_by("created_at")
        )
        active_count = active.count()
        shown = list(active[:MAX_JOBS_SHOWN])

        stage_names = {}
        for wo_id, name in (
            WorkOrderStage.objects.filter(
                organization=org, assigned_to=mechanic,
                work_order_id__in=[wo.id for wo in shown], completed_at__isnull=True,
            ).order_by("sequence", "created_at").values_list("work_order_id", "name")
        ):
            stage_names.setdefault(wo_id, []).append(name)

        jobs = []
        for wo in shown:
            jobs.append({
                "id":            str(wo.id),
                "number":        wo.number,
                "status":        wo.status,
                "status_label":  STATUS_LABELS.get(wo.status, wo.status),
                "plate_number":  wo.vehicle.plate_number,
                "vehicle_model": wo.vehicle.model,
                "is_responsible": wo.assigned_to_id == mechanic.id,
                "my_stages":     stage_names.get(wo.id, []),
                "work_started_at": wo.work_started_at,
                "created_at":    wo.created_at,
                "photo_count":   wo.photo_count,
            })

        return Response({
            "success": True,
            "mechanic": {"id": str(mechanic.id), "name": mechanic.name},
            "organization": {"name": org.name},
            "login": {"phone": account.phone},
            "target": {
                "year": year,
                "month": month,
                "days_left": last_day - today.day,
                "monthly_target": target,
                "labor_revenue": labor,
                "percent_of_target": percent_of_target(labor, target),
            },
            "counts": {"done_this_month": done_this_month, "in_progress": active_count},
            "jobs": jobs,
        })


class MechanicChangePinView(APIView):
    authentication_classes = [MechanicJWTAuthentication]
    permission_classes = [IsMechanicAuthenticated]

    def post(self, request):
        account = request.user
        try:
            change_pin(
                account,
                current_pin=request.data.get("current_pin", ""),
                new_pin=request.data.get("new_pin", ""),
            )
        except MechanicAccountError as e:
            return Response({"success": False, "message": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        # Every other phone is logged out (token_version went up); this
        # one gets a fresh token, keeping its "stay logged in" choice.
        token, expires_at = generate_mechanic_access_token(
            account, remember=token_remembered(request.auth or ""),
        )
        return Response({
            "success": True,
            "message": "PIN berhasil diganti.",
            "session": _session_body(account, token, expires_at),
        })
