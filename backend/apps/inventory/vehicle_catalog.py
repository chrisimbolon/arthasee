# =============================================================================
# === backend/apps/inventory/vehicle_catalog.py ===
# =============================================================================
"""
Arthasee — Inventory: the vehicle brand/model list for part fitment
("Cocok untuk kendaraan"), 12 Dec 2026.

Pak Made's notes: when adding a part or receiving it through a PO, record
which cars it fits: brand -> model (Yaris, Avanza, Rush, Innova...) ->
production years.

This list lives in code, not in a database table, on purpose:
  * it is the same for every shop and changes only when we ship;
  * adding a model or brand later is a one-line change here, with no
    migration (PartFitment.brand deliberately has no `choices=` for the
    same reason, and is checked against BRANDS by the serializer instead);
  * a model a shop needs that is not here is added per shop as a
    VehicleModel row ("+ Model baru" in the part form), and shows up next
    to these for that shop only.

Model names are matched case-insensitively and with spaces collapsed, so
"innova", "Innova" and " INNOVA " are the same model.
"""

# Brand code -> label. Order is the order shown in the part form: the five
# brands Arthasee already had first, then the other brands common in Batam.
BRANDS = {
    "TOYOTA":     "Toyota",
    "HONDA":      "Honda",
    "DAIHATSU":   "Daihatsu",
    "SUZUKI":     "Suzuki",
    "MITSUBISHI": "Mitsubishi",
    "NISSAN":     "Nissan",
    "ISUZU":      "Isuzu",
    "MAZDA":      "Mazda",
    "WULING":     "Wuling",
    "HYUNDAI":    "Hyundai",
    "KIA":        "Kia",
}

# Brand code -> the models every shop sees. Alphabetical within a brand.
MODELS = {
    "TOYOTA": [
        "Agya", "Alphard", "Avanza", "C-HR", "Calya", "Camry", "Corolla Altis",
        "Corolla Cross", "Fortuner", "Hiace", "Hilux", "Innova", "Innova Zenix",
        "Kijang", "Land Cruiser", "Raize", "Rush", "Sienta", "Veloz", "Vios",
        "Voxy", "Yaris", "Yaris Cross",
    ],
    "HONDA": [
        "Accord", "BR-V", "Brio", "City", "Civic", "CR-V", "Freed", "HR-V",
        "Jazz", "Mobilio", "Odyssey", "WR-V",
    ],
    "DAIHATSU": [
        "Ayla", "Gran Max", "Luxio", "Rocky", "Sigra", "Sirion", "Taruna",
        "Terios", "Xenia",
    ],
    "SUZUKI": [
        "APV", "Baleno", "Carry", "Ertiga", "Grand Vitara", "Ignis", "Jimny",
        "Karimun Wagon R", "S-Presso", "Splash", "Swift", "XL7",
    ],
    "MITSUBISHI": [
        "Colt Diesel", "L300", "Lancer", "Mirage", "Outlander", "Pajero Sport",
        "Triton", "Xforce", "Xpander", "Xpander Cross",
    ],
    "NISSAN": [
        "Grand Livina", "Juke", "Kicks", "Livina", "Magnite", "March", "Navara",
        "Serena", "Terra", "X-Trail",
    ],
    "ISUZU": ["D-Max", "Elf", "MU-X", "Panther", "Traga"],
    "MAZDA": ["BT-50", "Biante", "CX-3", "CX-30", "CX-5", "Mazda2", "Mazda3"],
    "WULING": ["Air ev", "Almaz", "Confero", "Cortez", "Formo"],
    "HYUNDAI": ["Creta", "Grand i10", "H-1", "Ioniq 5", "Palisade", "Santa Fe", "Stargazer"],
    "KIA": ["Carnival", "Picanto", "Rio", "Seltos", "Sonet", "Sportage"],
}

assert set(MODELS) == set(BRANDS), "every brand needs a model list (it may be empty)"

# Oldest production year accepted on a fitment row.
EARLIEST_YEAR = 1950


def normalise_model_name(name):
    """' innova   zenix ' -> 'innova zenix' (for comparing, not for showing)."""
    return " ".join((name or "").split()).casefold()


def clean_model_name(name):
    """' Innova   Zenix ' -> 'Innova Zenix' (for storing and showing)."""
    return " ".join((name or "").split())


def brand_label(code):
    return BRANDS.get(code, code)


def catalog_model(brand, name):
    """The catalog's own spelling of `name` for `brand`, or None if absent."""
    wanted = normalise_model_name(name)
    for model in MODELS.get(brand, []):
        if normalise_model_name(model) == wanted:
            return model
    return None
