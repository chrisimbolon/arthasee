"""
26 Dec 2026 — filters on the Work Order list (Pak Made): mechanic, date,
payment status, vehicle brand/model. All optional, and they combine with each
other, with the status tab and with the search box.

  mechanic=<id> | none
  payment=UNBILLED | UNPAID | ISSUED | PARTIALLY_PAID | PAID | CANCELLED
  date_from=YYYY-MM-DD, date_to=YYYY-MM-DD   the day the WO was made (shop time)
  brand=TOYOTA, model=Avanza                 model only counts with a brand

A value that can't be read raises ValueError: showing the whole list as if it
were filtered would be worse than an error.
"""
import uuid
from datetime import date

from apps.inventory.vehicle_catalog import (BRANDS, MODELS, brand_label,
                                            normalise_model_name)
from django.db.models import Q

# Exactly what the "Status Pembayaran" pill shows: no invoice yet and a draft
# are both "Belum Ditagih". UNPAID is the one that spans two pills.
PAYMENT_FILTERS = {
    "UNBILLED": Q(service_record__invoice__isnull=True) | Q(service_record__invoice__status="DRAFT"),
    "UNPAID": Q(service_record__invoice__status__in=("ISSUED", "PARTIALLY_PAID")),
    "ISSUED": Q(service_record__invoice__status="ISSUED"),
    "PARTIALLY_PAID": Q(service_record__invoice__status="PARTIALLY_PAID"),
    "PAID": Q(service_record__invoice__status="PAID"),
    "CANCELLED": Q(service_record__invoice__status="CANCELLED"),
}


def _vehicle_q(brand, model):
    """
    Vehicles saved before Merek/Model existed have brand = "" and free text in
    `model` ("Toyota corolla"), so they are matched on that text.
    """
    chosen = Q(vehicle__brand=brand)
    old = Q(vehicle__brand="", vehicle__model__icontains=brand_label(brand))
    if model:
        chosen &= Q(vehicle__model_name__iexact=model)
        old &= Q(vehicle__model__icontains=model)
    return chosen | old


def apply_filters(orders, params):
    mechanic = params.get("mechanic")
    if mechanic == "none":
        orders = orders.filter(assigned_to__isnull=True)
    elif mechanic:
        try:
            orders = orders.filter(assigned_to_id=uuid.UUID(mechanic))
        except ValueError:
            raise ValueError("Filter mekanik tidak valid.") from None

    payment = params.get("payment")
    if payment:
        if payment not in PAYMENT_FILTERS:
            raise ValueError("Filter status pembayaran tidak valid.")
        orders = orders.filter(PAYMENT_FILTERS[payment])

    for name, lookup in (("date_from", "created_at__date__gte"), ("date_to", "created_at__date__lte")):
        value = params.get(name)
        if value:
            try:
                orders = orders.filter(**{lookup: date.fromisoformat(value)})
            except ValueError:
                raise ValueError("Filter tanggal tidak valid.") from None

    brand = params.get("brand")
    if brand:
        orders = orders.filter(_vehicle_q(brand, params.get("model")))
    return orders


def filter_options(orders):
    """Only what this shop's own Work Orders contain, so no choice is a dead end."""
    mechanics = (
        orders.filter(assigned_to__isnull=False).order_by("assigned_to__name")
        .values_list("assigned_to_id", "assigned_to__name").distinct()
    )
    vehicles = orders.order_by().values_list("vehicle__brand", "vehicle__model_name", "vehicle__model").distinct()

    found = {}  # brand code -> {normalised model name: name to show}
    for brand, model_name, text in vehicles:
        if brand:
            models = found.setdefault(brand, {})
            if model_name:
                models.setdefault(normalise_model_name(model_name), model_name)
            continue
        text = text.casefold()
        for code, label in BRANDS.items():
            if label.casefold() in text:
                models = found.setdefault(code, {})
                for name in MODELS.get(code, []):
                    if name.casefold() in text:
                        models.setdefault(normalise_model_name(name), name)

    return {
        "mechanics": [{"id": str(pk), "name": name} for pk, name in mechanics],
        "brands": [
            {"code": code, "label": brand_label(code), "models": [models[key] for key in sorted(models)]}
            for code, models in sorted(found.items(), key=lambda item: brand_label(item[0]).casefold())
        ],
    }
