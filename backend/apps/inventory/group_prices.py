"""
A part's own price per price group (27 Dec 2026, Golongan Harga).

The only write path for PartGroupPrice. No row = the part follows Reguler
(Part.unit_price). Which price a customer pays: apps/service/pricing.py.
"""
from decimal import Decimal, InvalidOperation

from django.db import transaction

from .models import Part, PartFieldChange, PartGroupPrice

MAX_PRICE = Decimal("9999999999.99")  # DecimalField(12, 2)


def _clean(raw, name):
    """None or "" = follow Reguler."""
    if raw in (None, ""):
        return None
    try:
        price = Decimal(str(raw))
    except (InvalidOperation, ValueError):
        raise ValueError(f"Harga {name} harus berupa angka.")
    if not price.is_finite() or price <= 0 or price > MAX_PRICE:
        raise ValueError(f"Harga {name} harus lebih dari 0. Kosongkan kalau sama dengan Reguler.")
    return price.quantize(Decimal("0.01"))


def _rp(price):
    return "(ikut Reguler)" if price is None else "Rp " + f"{price:,.0f}".replace(",", ".")


def set_group_prices(part, prices, *, changed_by=None):
    """
    {price group id: price or None}. Only the groups that are sent change.
    All or nothing; every real change is one line in Riwayat Perubahan.
    """
    from apps.service.models import PriceGroup

    if not isinstance(prices, dict):
        raise ValueError("Format harga golongan tidak valid.")
    groups = {str(g.pk): g for g in PriceGroup.objects.filter(organization_id=part.organization_id)}
    cleaned = []
    for group_id, raw in prices.items():
        group = groups.get(str(group_id))
        if group is None:
            raise ValueError("Golongan harga tidak ditemukan — muat ulang halaman.")
        cleaned.append((group, _clean(raw, group.name)))

    with transaction.atomic():
        locked = Part.objects.select_for_update().get(pk=part.pk)
        current = {row.price_group_id: row for row in PartGroupPrice.objects.filter(part=locked)}
        for group, price in cleaned:
            row = current.get(group.pk)
            old = row.price if row else None
            if old == price:
                continue
            if price is None:
                row.delete()
            elif row is None:
                PartGroupPrice.objects.create(
                    organization=locked.organization, part=locked, price_group=group, price=price,
                )
            else:
                row.price = price
                row.save(update_fields=["price"])
            PartFieldChange.objects.create(
                organization=locked.organization, part=locked,
                field_name="group_price", field_label=f"Harga {group.name}",
                old_value=_rp(old), new_value=_rp(price), changed_by=changed_by,
            )
