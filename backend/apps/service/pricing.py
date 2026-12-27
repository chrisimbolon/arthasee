"""
Which price a customer pays (27 Dec 2026, Golongan Harga).

The one place that turns a customer's price group into a price. Every door that
fills in a price asks here: estimate lines, closing a Work Order, the invoice's
jasa suggestions, a part added on a draft invoice.

  * Reguler is the base and has no row: price_group = None.
  * Part and fluid: the group's own price for that part, otherwise Reguler
    (apps/inventory/group_prices.py writes those).
  * Jasa: the Daftar Jasa price for the vehicle's class, plus or minus the
    group's percent, rounded to the nearest Rp 1.000.
  * One job, one group: an estimate keeps the group it was made with, and
    everything added to that job later is priced in the same group.

A group that is switched off counts as Reguler for anything new.
"""
from decimal import ROUND_HALF_UP, Decimal

from django.db import transaction

from .models import Customer, PriceGroup

REGULAR_NAME = "Reguler"
PERCENT_MIN, PERCENT_MAX = -90, 100
MAX_NAME = 40
THOUSAND = Decimal("1000")


def is_owner(user, organization_id):
    return user.memberships.filter(organization_id=organization_id, is_active=True, role="owner").exists()


# ── Which group ─────────────────────────────────────────────────────────
def effective_group(customer):
    """The group new prices use for this customer, or None for Reguler."""
    group = customer.price_group
    if group is None or not group.is_active or group.customer_type != customer.customer_type:
        return None
    return group


def job_group(vehicle, work_order=None):
    """The group for something added to a job: its estimate's, if it has one."""
    estimate = getattr(work_order, "estimate", None) if work_order is not None else None
    return estimate.price_group if estimate is not None else effective_group(vehicle.customer)


# ── Which price ─────────────────────────────────────────────────────────
def part_price(part, group):
    if group is not None:
        for row in part.group_prices.all():
            if row.price_group_id == group.pk:
                return row.price
    return part.unit_price


def labor_price(price, group):
    """`price` is the Daftar Jasa price for this vehicle's class."""
    if group is None or group.labor_percent == 0:
        return price
    exact = price * (100 + group.labor_percent) / Decimal(100)
    rounded = (exact / THOUSAND).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * THOUSAND
    # A very small price must not become free by rounding.
    result = rounded if rounded > 0 else exact.quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return result.quantize(Decimal("0.01"))


def quote(*, vehicle, group, part=None, service_item=None):
    """(price for this group, Reguler price), or (None, None) for typed jasa."""
    if part is not None:
        return part_price(part, group), part.unit_price
    if service_item is not None:
        regular, _source = service_item.price_for(vehicle)
        return labor_price(regular, group), regular
    return None, None


# ── Choosing a customer's group ─────────────────────────────────────────
def clean_customer_group(*, organization_id, user, customer_type, current, group):
    """
    The group to store when a customer is saved. `current` is what is stored
    now, `group` what was asked for. Only the owner may choose a group. When
    the customer's type changes and the old group doesn't belong to the new
    type, the customer goes back to Reguler. Raises ValueError otherwise.
    """
    if current is not None and current.customer_type != customer_type:
        if group == current:
            group = None
        current = None
    if group == current:
        return group
    if user is None or not is_owner(user, organization_id):
        raise ValueError("Hanya pemilik bengkel yang bisa mengubah golongan harga.")
    if group is None:
        return None
    if group.organization_id != organization_id:
        raise ValueError("Golongan harga tidak ditemukan.")
    if not group.is_active:
        raise ValueError(f"Golongan {group.name} sedang nonaktif.")
    if group.customer_type != customer_type:
        raise ValueError(f"Golongan {group.name} bukan untuk jenis pelanggan ini.")
    return group


# ── Pengaturan -> Golongan Harga ────────────────────────────────────────
def in_use_ids(organization):
    """Groups that can't be deleted: a customer, estimate or part price uses them."""
    used = set()
    for relation in ("customers", "estimates", "part_prices"):
        used |= set(
            PriceGroup.objects.filter(organization=organization, **{f"{relation}__isnull": False})
            .values_list("pk", flat=True)
        )
    return used


def _clean_row(raw):
    if not isinstance(raw, dict):
        raise ValueError("Format golongan tidak valid.")
    name = " ".join(str(raw.get("name") or "").split())
    if not name:
        raise ValueError("Nama golongan wajib diisi.")
    if len(name) > MAX_NAME:
        raise ValueError(f"Nama golongan maksimal {MAX_NAME} huruf.")
    if name.lower() == REGULAR_NAME.lower():
        raise ValueError("Reguler sudah ada sebagai harga dasar — pakai nama lain.")
    customer_type = raw.get("customer_type")
    if customer_type not in dict(Customer.CUSTOMER_TYPE_CHOICES):
        raise ValueError(f"Pilih jenis pelanggan untuk golongan {name}.")
    percent = str(raw.get("labor_percent", 0)).strip()
    try:
        labor_percent = int(percent)
    except ValueError:
        raise ValueError(f"Persen jasa golongan {name} harus angka bulat.")
    if not PERCENT_MIN <= labor_percent <= PERCENT_MAX:
        raise ValueError(f"Persen jasa golongan {name} harus antara {PERCENT_MIN} dan {PERCENT_MAX}.")
    return {
        "name": name, "customer_type": customer_type,
        "labor_percent": labor_percent, "is_active": raw.get("is_active", True) is not False,
    }


def save_price_groups(organization, *, groups, show_on_estimate):
    """
    Replaces the shop's whole list in one go, or changes nothing. A group left
    out of `groups` is deleted, which is refused while anything uses it.
    """
    if not isinstance(groups, list):
        raise ValueError("Format golongan tidak valid.")
    if not isinstance(show_on_estimate, bool):
        raise ValueError("Pilihan tampil di estimasi tidak valid.")

    with transaction.atomic():
        # Two owners saving at once: the second waits, then sees the first.
        org = type(organization).objects.select_for_update().get(pk=organization.pk)
        existing = {str(g.pk): g for g in PriceGroup.objects.filter(organization=org)}
        used = in_use_ids(org)
        names, keep = set(), set()

        for raw in groups:
            values = _clean_row(raw)
            if values["name"].lower() in names:
                raise ValueError(f"Nama golongan {values['name']} dipakai dua kali.")
            names.add(values["name"].lower())

            row_id = raw.get("id")
            if not row_id:
                PriceGroup.objects.create(organization=org, **values)
                continue
            group = existing.get(str(row_id))
            if group is None:
                raise ValueError("Golongan tidak ditemukan — muat ulang halaman.")
            keep.add(str(row_id))
            if values["customer_type"] != group.customer_type and group.customers.exists():
                raise ValueError(
                    f"Golongan {group.name} masih dipakai pelanggan — jenis pelanggannya tidak bisa diubah."
                )
            for field, value in values.items():
                setattr(group, field, value)
            group.save()

        for row_id, group in existing.items():
            if row_id in keep:
                continue
            if group.pk in used:
                raise ValueError(f"Golongan {group.name} sudah dipakai — nonaktifkan saja.")
            group.delete()

        org.show_price_group = show_on_estimate
        org.save(update_fields=["show_price_group"])
