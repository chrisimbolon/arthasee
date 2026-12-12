# =============================================================================
# === backend/apps/inventory/fitment.py ===
# =============================================================================
"""
Arthasee — Inventory: part fitment ("Cocok untuk kendaraan"), 12 Dec 2026.

The one place fitment rows are read, checked and written:

  * effective_fitments(part) -> what the API shows for a part (part list,
    part form, Penerimaan Barang lines);
  * replace_fitments(part, rows, changed_by) -> the only write path (PUT
    /api/parts/<id>/fitments/): checks every row, drops duplicates, swaps
    the rows in one transaction and records the change in Riwayat
    Perubahan;
  * catalog_for(organization) / add_shop_model(...) -> the brand/model
    list the part form offers, shared models plus this shop's own.

The old single Merk Kendaraan (Part.vehicle_brand) is folded in without a
data migration: a spare part with no fitment rows but a vehicle_brand shows
one brand-wide row standing in for it ("Toyota (semua model)", legacy=True).
The first time fitment is saved for that part, real rows replace it and
vehicle_brand is cleared — so every old brand converts as Made edits parts,
and nothing is lost or shown differently before then.
"""
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import Part, PartFieldChange, PartFitment, VehicleModel
from .vehicle_catalog import (BRANDS, EARLIEST_YEAR, MODELS, brand_label,
                              catalog_model, clean_model_name,
                              normalise_model_name)

FIELD_NAME  = "fitments"
FIELD_LABEL = "Cocok untuk Kendaraan"
MAX_ROWS    = 50
MAX_MODEL_NAME = 60


def latest_year():
    """Newest production year accepted: next year (new models arrive early)."""
    return timezone.localdate().year + 1


def year_range_text(year_from, year_to):
    if year_from and year_to:
        return str(year_from) if year_from == year_to else f"{year_from}–{year_to}"
    if year_from:
        return f"{year_from}–"
    if year_to:
        return f"–{year_to}"
    return ""


def fitment_label(brand, model, year_from, year_to):
    """'Toyota Avanza 2012–2021', 'Toyota Rush 2018–', 'Toyota (semua model)'."""
    name = f"{brand_label(brand)} {model}" if model else f"{brand_label(brand)} (semua model)"
    years = year_range_text(year_from, year_to)
    return f"{name} {years}" if years else name


def _row_dict(*, id, brand, model, year_from, year_to, legacy):
    return {
        "id": id,
        "brand": brand,
        "brand_label": brand_label(brand),
        "model": model,
        "year_from": year_from,
        "year_to": year_to,
        "label": fitment_label(brand, model, year_from, year_to),
        "legacy": legacy,
    }


def effective_fitments(part):
    """
    What `part` fits, as plain dicts for the API, in display order. Fluids
    fit every car and return []. Uses part.fitments.all(), so a caller
    listing many parts should prefetch_related("fitments").
    """
    if part.item_type == Part.ItemType.FLUID:
        return []
    rows = list(part.fitments.all())
    if rows:
        return [
            _row_dict(id=str(r.id), brand=r.brand, model=r.model,
                      year_from=r.year_from, year_to=r.year_to, legacy=False)
            for r in rows
        ]
    if part.vehicle_brand:
        return [_row_dict(id=None, brand=part.vehicle_brand, model="",
                          year_from=None, year_to=None, legacy=True)]
    return []


def _summary(rows):
    return "; ".join(r["label"] for r in rows)


def _shop_models(organization, brand):
    return list(
        VehicleModel.objects.filter(organization=organization, brand=brand)
        .values_list("name", flat=True)
    )


def _resolve_model(organization, brand, name, shop_cache):
    """The stored spelling of a model, or None when it is on neither list."""
    found = catalog_model(brand, name)
    if found:
        return found
    if brand not in shop_cache:
        shop_cache[brand] = _shop_models(organization, brand)
    wanted = normalise_model_name(name)
    for shop_model in shop_cache[brand]:
        if normalise_model_name(shop_model) == wanted:
            return shop_model
    return None


def resolve_vehicle_model(organization, brand, name):
    """
    12 Dec 2026 — the stored spelling of model `name` for `brand`, from the
    shared list or this shop's own models, or None when it is on neither.
    Public so the vehicle form (apps.service VehicleSerializer) checks
    Merek/Model with exactly the same rule as part fitment.
    """
    name = clean_model_name(str(name or ""))
    if brand not in BRANDS or not name:
        return None
    return _resolve_model(organization, brand, name, {})


def _parse_year(value, row_no, label, errors):
    if value in (None, ""):
        return None
    try:
        year = int(str(value).strip())
    except (TypeError, ValueError):
        errors.append(f"Baris {row_no}: {label} harus berupa tahun, mis. 2015.")
        return None
    if not EARLIEST_YEAR <= year <= latest_year():
        errors.append(f"Baris {row_no}: {label} harus antara {EARLIEST_YEAR} dan {latest_year()}.")
        return None
    return year


def clean_rows(organization, rows):
    """
    Checks the rows a client sent and returns them cleaned, in order,
    duplicates removed: [(brand, model, year_from, year_to), ...].
    Raises ValidationError with one readable message per problem.
    """
    if not isinstance(rows, list):
        raise ValidationError(["Data kecocokan harus berupa daftar."])
    if len(rows) > MAX_ROWS:
        raise ValidationError([f"Maksimal {MAX_ROWS} baris kecocokan per part."])

    errors, cleaned, seen, shop_cache = [], [], set(), {}
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            errors.append(f"Baris {index}: format tidak dikenali.")
            continue
        brand = str(row.get("brand") or "").strip().upper()
        if brand not in BRANDS:
            errors.append(f"Baris {index}: pilih merek kendaraan.")
            continue
        model_input = clean_model_name(str(row.get("model") or ""))
        model = ""
        if model_input:
            model = _resolve_model(organization, brand, model_input, shop_cache)
            if model is None:
                errors.append(
                    f"Baris {index}: model “{model_input}” belum ada di daftar {brand_label(brand)} — "
                    f"tambahkan dulu lewat “+ Model baru”."
                )
                continue
        year_from = _parse_year(row.get("year_from"), index, "Tahun dari", errors)
        year_to = _parse_year(row.get("year_to"), index, "Tahun sampai", errors)
        if year_from and year_to and year_from > year_to:
            errors.append(f"Baris {index}: tahun dari ({year_from}) tidak boleh setelah tahun sampai ({year_to}).")
            continue
        key = (brand, normalise_model_name(model), year_from, year_to)
        if key in seen:
            continue
        seen.add(key)
        cleaned.append((brand, model, year_from, year_to))

    if errors:
        raise ValidationError(errors)
    return cleaned


def replace_fitments(part, rows, *, changed_by=None):
    """
    The only write path for fitment: replaces all of `part`'s rows with
    `rows` (client dicts: brand, model, year_from, year_to). Clears the old
    vehicle_brand (it is now expressed by the rows, or deliberately
    removed). Records one PartFieldChange when what the part fits actually
    changed. Returns the new effective_fitments(part).
    """
    if part.item_type == Part.ItemType.FLUID:
        if rows:
            raise ValidationError(["Fluida cocok untuk semua kendaraan — kecocokan hanya untuk Spare Part."])
        return []

    cleaned = clean_rows(part.organization, rows)

    with transaction.atomic():
        locked = Part.objects.select_for_update().get(pk=part.pk)
        before = _summary(effective_fitments(locked))
        PartFitment.objects.filter(part=locked).delete()
        PartFitment.objects.bulk_create([
            PartFitment(organization=locked.organization, part=locked, brand=brand,
                        model=model, year_from=year_from, year_to=year_to)
            for brand, model, year_from, year_to in cleaned
        ])
        if locked.vehicle_brand:
            locked.vehicle_brand = ""
            locked.save(update_fields=["vehicle_brand", "updated_at"])
        after_rows = effective_fitments(locked)
        after = _summary(after_rows)
        if before != after:
            PartFieldChange.objects.create(
                organization=locked.organization, part=locked,
                field_name=FIELD_NAME, field_label=FIELD_LABEL,
                old_value=before, new_value=after, changed_by=changed_by,
            )

    part.vehicle_brand = locked.vehicle_brand
    return after_rows


def clear_for_fluid(part, *, changed_by=None):
    """A part that became a Fluida fits every car: drop its rows, keep the record."""
    if part.item_type != Part.ItemType.FLUID:
        return
    rows = list(PartFitment.objects.filter(part=part))
    if not rows:
        return
    before = "; ".join(fitment_label(r.brand, r.model, r.year_from, r.year_to) for r in rows)
    with transaction.atomic():
        PartFitment.objects.filter(part=part).delete()
        PartFieldChange.objects.create(
            organization=part.organization, part=part,
            field_name=FIELD_NAME, field_label=FIELD_LABEL,
            old_value=before, new_value="", changed_by=changed_by,
        )


def catalog_for(organization):
    """Every brand with its models: the shared list plus this shop's own."""
    shop = {}
    for brand, name in VehicleModel.objects.filter(organization=organization).values_list("brand", "name"):
        shop.setdefault(brand, []).append(name)
    brands = []
    for code, label in BRANDS.items():
        names = {normalise_model_name(m): m for m in MODELS.get(code, [])}
        for name in shop.get(code, []):
            names.setdefault(normalise_model_name(name), name)
        brands.append({
            "code": code,
            "label": label,
            "models": sorted(names.values(), key=normalise_model_name),
            "shop_models": sorted(shop.get(code, []), key=normalise_model_name),
        })
    return brands


def add_shop_model(organization, brand, name):
    """
    "+ Model baru": makes `name` available for `brand` in this shop.
    Returns (stored_name, created). A model already on either list is
    returned as it is stored, never duplicated.
    """
    brand = str(brand or "").strip().upper()
    if brand not in BRANDS:
        raise ValidationError(["Pilih merek kendaraan."])
    name = clean_model_name(str(name or ""))
    if not name:
        raise ValidationError(["Nama model tidak boleh kosong."])
    if len(name) > MAX_MODEL_NAME:
        raise ValidationError([f"Nama model maksimal {MAX_MODEL_NAME} karakter."])
    existing = _resolve_model(organization, brand, name, {})
    if existing:
        return existing, False
    VehicleModel.objects.create(organization=organization, brand=brand, name=name)
    return name, True
