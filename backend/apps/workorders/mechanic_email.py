# =============================================================================
# === backend/apps/workorders/mechanic_email.py ===
# =============================================================================
"""
Sends a mechanic their login PIN by email, through Resend — the same
provider and the same fail-soft shape as apps/customers/email.py.

One difference, on purpose: the result is NOT hidden from the caller.
The owner is the one pressing "Aktifkan login & kirim PIN", so if the
email didn't go out they must be told (and can press "Kirim ulang PIN"),
otherwise the mechanic just sits there with no PIN.

The PIN is in this email and nowhere else (it is never stored, logged or
shown to the owner). Names are HTML-escaped: a mechanic or shop name is
typed by people, and must never become markup in someone's inbox.

Settings (all optional — sensible fallbacks):
    RESEND_API_KEY            (already used by the customer portal)
    MECHANIC_PIN_FROM_EMAIL   default: CUSTOMER_MAGIC_LINK_FROM_EMAIL,
                              then "noreply@arthasee.com"
    FRONTEND_BASE_URL         for the login link (/mekanik/login)
"""
import logging

from django.conf import settings
from django.utils.html import escape

from .mechanic_accounts import format_login_phone

logger = logging.getLogger(__name__)

REASON_ACTIVATED = "activated"
REASON_RESET = "reset"


def _from_address() -> str:
    explicit = getattr(settings, "MECHANIC_PIN_FROM_EMAIL", "")
    if explicit:
        return explicit
    return getattr(settings, "CUSTOMER_MAGIC_LINK_FROM_EMAIL", "") or "noreply@arthasee.com"


def login_url() -> str:
    base = getattr(settings, "FRONTEND_BASE_URL", "http://localhost:3000").rstrip("/")
    return f"{base}/mekanik/login"


def send_mechanic_pin_email(account, pin: str, *, reason: str = REASON_ACTIVATED) -> bool:
    """True if Resend accepted the email, False otherwise (never raises)."""
    api_key = getattr(settings, "RESEND_API_KEY", "")
    if not api_key:
        logger.warning("RESEND_API_KEY not configured — mechanic PIN email not sent (account %s)", account.id)
        return False

    import resend
    resend.api_key = api_key

    org_name = account.organization.name
    subject = (
        f"PIN baru login mekanik — {org_name}" if reason == REASON_RESET
        else f"Akun login mekanik Anda — {org_name}"
    )
    try:
        resend.Emails.send({
            "from": _from_address(),
            "to": [account.email],
            "subject": subject,
            "html": build_pin_email_html(account, pin, reason=reason),
        })
        return True
    except Exception:
        logger.exception("Failed to send mechanic PIN email (account %s)", account.id)
        return False


def build_pin_email_html(account, pin: str, *, reason: str = REASON_ACTIVATED) -> str:
    org = escape(account.organization.name)
    name = escape(account.mechanic.name)
    phone = escape(format_login_phone(account.phone))
    url = escape(login_url())
    pin_spaced = escape(f"{pin[:3]} {pin[3:]}")
    intro = (
        "PIN login Anda baru saja diganti oleh pemilik bengkel. PIN lama sudah tidak berlaku."
        if reason == REASON_RESET
        else "Pemilik bengkel sudah membuatkan akun login untuk Anda. Dari HP Anda sendiri, "
             "Anda bisa melihat target bulanan dan pekerjaan yang ditugaskan ke Anda."
    )
    return f"""
    <div style="font-family: Helvetica, Arial, sans-serif; max-width: 480px; margin: 0 auto; color: #17181a;">
        <h2 style="margin-bottom: 4px;">{org}</h2>
        <p style="color: #5b6670; margin-top: 0;">Login Mekanik</p>
        <p>Halo {name},</p>
        <p>{intro}</p>
        <table style="margin: 18px 0; border-collapse: collapse;">
            <tr><td style="padding: 4px 16px 4px 0; color: #5b6670;">No. HP</td>
                <td style="padding: 4px 0; font-family: monospace; font-size: 16px;">{phone}</td></tr>
            <tr><td style="padding: 4px 16px 4px 0; color: #5b6670;">PIN</td>
                <td style="padding: 4px 0; font-family: monospace; font-size: 24px; font-weight: 700; letter-spacing: 4px;">{pin_spaced}</td></tr>
        </table>
        <p style="margin: 24px 0;">
            <a href="{url}" style="background: #c1401c; color: #ffffff; padding: 12px 24px; border-radius: 6px; text-decoration: none; font-weight: 600; display: inline-block;">
                Masuk sebagai Mekanik
            </a>
        </p>
        <p style="color: #5b6670; font-size: 13px;">Jangan berikan PIN ini kepada siapa pun. Anda bisa menggantinya sendiri setelah masuk (menu "Ganti PIN").</p>
        <p style="color: #5b6670; font-size: 13px;">Jika Anda tidak bekerja di {org}, abaikan email ini.</p>
    </div>
    """
