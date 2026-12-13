# =============================================================================
# === backend/apps/workorders/mechanic_accounts.py ===
# =============================================================================
"""
Mechanic login accounts (13 Dec 2026) — every rule in one place, no
HTTP in here: the owner-side views, the mechanic-side views and the
tests all call these functions, so the rules can't drift apart.

  * Phone: Indonesian mobile numbers, typed any common way
    ("0812 3456 7890", "+62 812-3456-7890", "62812...") — stored as
    digits starting "62" ("6281234567890"), shown as "0812-3456-7890".
  * PIN: exactly 6 digits, chosen at random by the system (never by
    the owner, never shown to the owner), sent to the mechanic's email.
    Obvious PINs (all one digit, straight runs like 123456 / 987654)
    are never generated and can't be chosen when changing it.
  * Wrong PIN 5 times in a row -> that login is locked for 15 minutes.
    While locked, the PIN is not even checked, so guessing stops.
    A correct login, a PIN reset or a PIN change clears the counter.
  * Unknown phone and wrong PIN give the SAME answer, and the unknown
    phone path still runs one password check, so neither the message
    nor the response time tells a stranger which numbers have logins.
"""
import re
import secrets
from dataclasses import dataclass
from datetime import timedelta
from typing import Optional

from django.contrib.auth.hashers import check_password, make_password
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import MechanicAccount

PIN_LENGTH = 6
MAX_FAILED_ATTEMPTS = 5
LOCKOUT_DURATION = timedelta(minutes=15)

PHONE_INVALID_MESSAGE = "No. HP tidak valid. Contoh: 0812 3456 7890."
PHONE_TAKEN_MESSAGE = "No. HP ini sudah dipakai akun login mekanik lain."
PIN_FORMAT_MESSAGE = "PIN harus 6 angka."
PIN_WEAK_MESSAGE = "PIN terlalu mudah ditebak (mis. 111111 atau 123456). Pilih angka lain."
LOGIN_FAILED_MESSAGE = "No. HP atau PIN salah."

_PIN_RE = re.compile(r"^\d{6}$")


class MechanicAccountError(ValueError):
    """A rule was broken — the message is safe to show the owner as is."""


# -- phone --------------------------------------------------------------------

def normalize_login_phone(raw) -> str:
    """
    "0812 3456 7890" / "+62 812-3456-7890" / "62 812 3456 7890" /
    "812 3456 7890" -> "6281234567890". Indonesian mobile numbers only
    (08xx / 628xx), 10–13 digits in the usual 08xx form — the same range
    the frontend checks (lib/mechanicPhone.ts). Raises
    MechanicAccountError with PHONE_INVALID_MESSAGE otherwise.
    """
    if raw is None:
        raise MechanicAccountError(PHONE_INVALID_MESSAGE)
    text = str(raw).strip()
    if not re.fullmatch(r"\+?[\d\s\-().]+", text or "x"):
        raise MechanicAccountError(PHONE_INVALID_MESSAGE)
    digits = re.sub(r"\D", "", text)
    if digits.startswith("62"):
        local = "0" + digits[2:]
    elif digits.startswith("0"):
        local = digits
    elif digits.startswith("8"):
        local = "0" + digits
    else:
        raise MechanicAccountError(PHONE_INVALID_MESSAGE)
    if not local.startswith("08") or not (10 <= len(local) <= 13):
        raise MechanicAccountError(PHONE_INVALID_MESSAGE)
    return "62" + local[1:]


def format_login_phone(normalized: str) -> str:
    """"6281234567890" -> "0812-3456-7890" (4-4-rest)."""
    if not normalized:
        return ""
    local = "0" + normalized[2:] if normalized.startswith("62") else normalized
    parts = [local[:4], local[4:8], local[8:]]
    return "-".join(p for p in parts if p)


# -- PIN ----------------------------------------------------------------------

def is_weak_pin(pin: str) -> bool:
    """All one digit (000000) or a straight run up/down (123456, 654321)."""
    if len(set(pin)) == 1:
        return True
    steps = {int(b) - int(a) for a, b in zip(pin, pin[1:])}
    return steps in ({1}, {-1})


def generate_pin() -> str:
    while True:
        pin = "".join(secrets.choice("0123456789") for _ in range(PIN_LENGTH))
        if not is_weak_pin(pin):
            return pin


def validate_new_pin(pin) -> str:
    pin = (pin or "").strip() if isinstance(pin, str) else ""
    if not _PIN_RE.match(pin):
        raise MechanicAccountError(PIN_FORMAT_MESSAGE)
    if is_weak_pin(pin):
        raise MechanicAccountError(PIN_WEAK_MESSAGE)
    return pin


_dummy_hash: Optional[str] = None


def _dummy_check(pin: str) -> None:
    """Same work as a real check, for a phone with no login (timing)."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = make_password(secrets.token_hex(8))
    check_password(pin, _dummy_hash)


# -- owner side ---------------------------------------------------------------

def _save_unique(account: MechanicAccount) -> None:
    """
    The unique-phone rule is checked in Python first (clear message) and
    enforced by the database (uniq_active_mechanic_login_phone) for the
    rare race where two owners save the same number at the same moment —
    that race also ends in PHONE_TAKEN_MESSAGE, never a 500.
    """
    try:
        with transaction.atomic():
            account.save()
    except IntegrityError:
        raise MechanicAccountError(PHONE_TAKEN_MESSAGE)


def activate_login(mechanic, *, phone, email, created_by=None):
    """
    Turn a mechanic's login on (first time, or again after it was turned
    off), or change its phone/email. Always issues a NEW PIN — the caller
    emails it — and ends every older session (token_version + 1).
    Returns (account, pin). The pin must go nowhere except that email
    (and the DEBUG-only dev_pin in the view).
    """
    if not mechanic.is_active:
        raise MechanicAccountError("Mekanik ini nonaktif — aktifkan mekaniknya dulu.")
    normalized = normalize_login_phone(phone)
    email = (email or "").strip()
    if not email:
        raise MechanicAccountError("Email mekanik wajib diisi — PIN dikirim ke email ini.")

    taken = MechanicAccount.objects.filter(phone=normalized, is_active=True).exclude(mechanic=mechanic)
    if taken.exists():
        raise MechanicAccountError(PHONE_TAKEN_MESSAGE)

    pin = generate_pin()
    now = timezone.now()
    account = MechanicAccount.objects.filter(mechanic=mechanic).first()
    if account is None:
        account = MechanicAccount(
            organization_id=mechanic.organization_id, mechanic=mechanic,
            created_by=created_by,
        )
    else:
        account.token_version += 1
    account.phone = normalized
    account.email = email
    account.pin_hash = make_password(pin)
    account.is_active = True
    account.failed_attempts = 0
    account.locked_until = None
    account.pin_sent_at = now
    _save_unique(account)
    return account, pin


def reset_pin(account: MechanicAccount):
    """New random PIN (caller emails it), unlocks, ends every session."""
    if not account.is_active:
        raise MechanicAccountError("Login mekanik ini sedang dimatikan — aktifkan dulu.")
    if not account.mechanic.is_active:
        raise MechanicAccountError("Mekanik ini nonaktif — aktifkan mekaniknya dulu.")
    pin = generate_pin()
    account.pin_hash = make_password(pin)
    account.token_version += 1
    account.failed_attempts = 0
    account.locked_until = None
    account.pin_sent_at = timezone.now()
    account.save(update_fields=[
        "pin_hash", "token_version", "failed_attempts", "locked_until", "pin_sent_at", "updated_at",
    ])
    return pin


def deactivate_login(account: MechanicAccount) -> None:
    """Turn the login off now: every phone using it is logged out."""
    if not account.is_active:
        return
    account.is_active = False
    account.token_version += 1
    account.save(update_fields=["is_active", "token_version", "updated_at"])


# -- mechanic side ------------------------------------------------------------

@dataclass
class LoginResult:
    account: Optional[MechanicAccount] = None
    locked_seconds: int = 0       # > 0: locked, try again after this many seconds

    @property
    def ok(self) -> bool:
        return self.account is not None


def _register_failure(account: MechanicAccount, now) -> LoginResult:
    account.failed_attempts += 1
    if account.failed_attempts >= MAX_FAILED_ATTEMPTS:
        account.locked_until = now + LOCKOUT_DURATION
    account.save(update_fields=["failed_attempts", "locked_until", "updated_at"])
    if account.is_locked(now):
        return LoginResult(locked_seconds=int((account.locked_until - now).total_seconds()))
    return LoginResult()


def authenticate_pin(phone, pin) -> LoginResult:
    """
    The whole login rule. Returns LoginResult(account=...) on success,
    LoginResult(locked_seconds=N) while locked (including the attempt
    that triggers the lock), LoginResult() for every other failure.
    Runs inside one transaction with the account row locked, so two
    guesses sent at the same moment can't both slip past the counter.
    """
    pin = pin if isinstance(pin, str) else ""
    try:
        normalized = normalize_login_phone(phone)
    except MechanicAccountError:
        _dummy_check(pin)
        return LoginResult()

    now = timezone.now()
    with transaction.atomic():
        account = (
            MechanicAccount.objects.select_for_update()
            .select_related("mechanic", "organization")
            .filter(phone=normalized, is_active=True)
            .first()
        )
        if account is None:
            _dummy_check(pin)
            return LoginResult()

        if account.is_locked(now):
            return LoginResult(locked_seconds=int((account.locked_until - now).total_seconds()))
        if account.locked_until is not None:
            # The lock ran out: a fresh set of attempts.
            account.locked_until = None
            account.failed_attempts = 0

        if not _PIN_RE.match(pin) or not check_password(pin, account.pin_hash):
            return _register_failure(account, now)

        # A login that can't be used (mechanic or shop turned off) is
        # refused AFTER the PIN check, with the same generic message,
        # so it reveals nothing to someone who doesn't know the PIN.
        if not account.mechanic.is_active or not account.organization.is_active:
            return LoginResult()

        account.failed_attempts = 0
        account.last_login_at = now
        account.save(update_fields=["failed_attempts", "locked_until", "last_login_at", "updated_at"])
        return LoginResult(account=account)


def change_pin(account: MechanicAccount, *, current_pin, new_pin) -> None:
    """
    The mechanic picks their own PIN. A wrong current PIN counts toward
    the same 5-strikes lock as the login form (otherwise a phone left
    logged in would be an unlimited PIN-guessing machine).
    Ends every OTHER session (token_version + 1) — the view hands the
    calling phone a fresh token.
    """
    new_pin = validate_new_pin(new_pin)
    current_pin = current_pin if isinstance(current_pin, str) else ""
    now = timezone.now()
    error = None
    # No raise inside the atomic block: a wrong current PIN must still
    # COUNT (the failure is saved), and raising here would roll it back.
    with transaction.atomic():
        locked = MechanicAccount.objects.select_for_update().get(pk=account.pk)
        if locked.is_locked(now):
            minutes = max(1, int((locked.locked_until - now).total_seconds() // 60) + 1)
            error = f"Terlalu banyak PIN salah. Coba lagi dalam {minutes} menit."
        else:
            if locked.locked_until is not None:
                locked.locked_until = None
                locked.failed_attempts = 0
            if not _PIN_RE.match(current_pin) or not check_password(current_pin, locked.pin_hash):
                result = _register_failure(locked, now)
                error = ("PIN lama salah 5 kali — akun dikunci 15 menit."
                         if result.locked_seconds else "PIN lama salah.")
            elif current_pin == new_pin:
                error = "PIN baru harus berbeda dari PIN lama."
            else:
                locked.pin_hash = make_password(new_pin)
                locked.failed_attempts = 0
                locked.locked_until = None
                locked.token_version += 1
                locked.save(update_fields=[
                    "pin_hash", "failed_attempts", "locked_until", "token_version", "updated_at",
                ])
    if error:
        raise MechanicAccountError(error)
    account.refresh_from_db()
