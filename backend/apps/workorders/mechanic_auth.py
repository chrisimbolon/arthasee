# =============================================================================
# === backend/apps/workorders/mechanic_auth.py ===
# =============================================================================
"""
Mechanic login tokens (13 Dec 2026) — built exactly like the customer
portal's (apps/customers/auth.py), for the same reason Chris gave there:
"Complete separation from CustomUser is essential for security."

  * A plain PyJWT token with token_type "mechanic_access". simplejwt
    (every owner endpoint) only accepts token_type "access", so a
    mechanic token sent to an owner endpoint is a 401 — never a
    half-working owner session.
  * Signed with its own key: MECHANIC_AUTH_SECRET_KEY when set, else a
    key DERIVED from SECRET_KEY (salted_hmac), never SECRET_KEY itself —
    so even with no new setting, a mechanic token's signature can't be
    valid for any other token system in the app, and vice versa.
  * Each token carries the account's token_version; resetting the PIN,
    changing it or turning the login off bumps the version, which ends
    every older session at once. Each request also re-checks that the
    login, the mechanic and the shop are all still active.
  * Lifetime: 30 days with "Tetap masuk di HP ini", 12 hours without.

request.user on a mechanic endpoint is the MechanicAccount itself — not
a CustomUser, deliberately with no is_authenticated attribute (same as
Customer), so pairing it with the wrong permission class crashes loudly
instead of silently letting someone in. IsMechanicAuthenticated is the
only permission to use with MechanicJWTAuthentication.
"""
from datetime import timedelta

import jwt
from django.conf import settings
from django.utils import timezone
from django.utils.crypto import salted_hmac
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.permissions import BasePermission

from .models import MechanicAccount

TOKEN_TYPE = "mechanic_access"
REMEMBER_LIFETIME = timedelta(days=30)
SESSION_LIFETIME = timedelta(hours=12)
SESSION_ENDED_MESSAGE = "Sesi berakhir — silakan masuk lagi."


def _signing_key() -> str:
    explicit = getattr(settings, "MECHANIC_AUTH_SECRET_KEY", "")
    if explicit:
        return explicit
    return salted_hmac(
        "apps.workorders.mechanic_auth", "signing-key", algorithm="sha256",
    ).hexdigest()


def generate_mechanic_access_token(account: MechanicAccount, *, remember: bool):
    """Returns (token, expires_at)."""
    now = timezone.now()
    expires_at = now + (REMEMBER_LIFETIME if remember else SESSION_LIFETIME)
    payload = {
        "token_type":  TOKEN_TYPE,
        "account_id":  str(account.id),
        "mechanic_id": str(account.mechanic_id),
        "org_id":      str(account.organization_id),
        "ver":         account.token_version,
        "rem":         bool(remember),
        "iat":         int(now.timestamp()),
        "exp":         int(expires_at.timestamp()),
    }
    return jwt.encode(payload, _signing_key(), algorithm="HS256"), expires_at


def token_remembered(token: str) -> bool:
    """Was this (already verified) token issued with "stay logged in"?"""
    try:
        payload = jwt.decode(token, _signing_key(), algorithms=["HS256"])
    except jwt.InvalidTokenError:
        return False
    return bool(payload.get("rem"))


class MechanicJWTAuthentication(BaseAuthentication):

    def authenticate(self, request):
        header = request.META.get("HTTP_AUTHORIZATION", "")
        if not header.startswith("Bearer "):
            return None
        token = header[len("Bearer "):].strip()
        try:
            payload = jwt.decode(token, _signing_key(), algorithms=["HS256"])
        except jwt.ExpiredSignatureError:
            raise AuthenticationFailed(SESSION_ENDED_MESSAGE)
        except jwt.InvalidTokenError:
            # Not a mechanic token at all (an owner or customer token on
            # a shared phone): fall through, IsMechanicAuthenticated
            # then refuses it.
            return None
        if payload.get("token_type") != TOKEN_TYPE:
            return None

        account = (
            MechanicAccount.objects.select_related("mechanic", "organization")
            .filter(id=payload.get("account_id")).first()
        )
        if (
            account is None
            or not account.is_active
            or account.token_version != payload.get("ver")
            or str(account.mechanic_id) != payload.get("mechanic_id")
            or str(account.organization_id) != payload.get("org_id")
            or not account.mechanic.is_active
            or not account.organization.is_active
        ):
            raise AuthenticationFailed(SESSION_ENDED_MESSAGE)
        return (account, token)

    def authenticate_header(self, request):
        # Makes DRF answer 401 (not 403) when no valid token was sent,
        # so the app knows to show the login screen.
        return 'Bearer realm="mechanic"'


class IsMechanicAuthenticated(BasePermission):

    def has_permission(self, request, view):
        return isinstance(request.user, MechanicAccount)
