# =============================================================================
# === backend/apps/inventory/stock_alerts.py ===
# =============================================================================
"""
Arthasee — Inventory: "Stok Perlu Diisi" (12 Dec 2026).

The ONE place that decides whether a part needs restocking. Everything that
shows a stock alert goes through here, so no two screens can disagree:

  * PartListView ?low_stock=true          -> needs_restock_filter()
  * reports.stock_summary()                -> needs_restock_q()
  * PartRestockAlertsView (Ringkasan card) -> parts_needing_restock()
  * PartSerializer.alert_threshold         -> alert_threshold()

The rule, from Made's notes:

  tier            alerts when stock is at or below
  -------------   ---------------------------------------------
  MAHAL           the shop's stock_alert_mahal        (default 0)
  SEDANG          the shop's stock_alert_sedang       (default 2)
  CEPAT_HABIS     the shop's stock_alert_cepat_habis  (default 5)
  CUSTOM          this part's own minimum_stock
  NOT_STOCKED     never

Stock at or below zero always alerts for every tier except NOT_STOCKED, even
if a threshold were somehow negative. So "alerts" means
current_stock <= max(threshold, 0). The Python function and the database
query below say the same thing two ways; StockAlertRuleAgreementTests checks
that they agree, part by part.

reorder_cadence ("Frekuensi Pengecekan") no longer plays any part here. The
old "HARIAN never alerts" rule was retired on 12 Dec 2026.
"""
from dataclasses import dataclass
from decimal import Decimal

from django.db.models import F, Q

from .models import Part

Level = Part.StockAlertLevel

ZERO = Decimal("0")

# Order on the Ringkasan card, after "out of stock first": the costlier the
# tier, the higher it sits. NOT_STOCKED never appears, so it has no place.
LEVEL_ORDER = {
    Level.MAHAL:       0,
    Level.SEDANG:      1,
    Level.CEPAT_HABIS: 2,
    Level.CUSTOM:      3,
}


@dataclass(frozen=True)
class AlertThresholds:
    """One shop's three tier numbers (Pengaturan -> Peringatan Stok)."""
    mahal: Decimal
    sedang: Decimal
    cepat_habis: Decimal

    @classmethod
    def for_organization(cls, organization):
        return cls(
            mahal=organization.stock_alert_mahal,
            sedang=organization.stock_alert_sedang,
            cepat_habis=organization.stock_alert_cepat_habis,
        )

    def for_tier(self, level):
        """The shop's number for a tier; None for CUSTOM / NOT_STOCKED."""
        return {
            Level.MAHAL:       self.mahal,
            Level.SEDANG:      self.sedang,
            Level.CEPAT_HABIS: self.cepat_habis,
        }.get(level)


def alert_threshold(part, thresholds):
    """
    The stock level at or below which `part` alerts, or None when it never
    does (NOT_STOCKED, or an unknown level — never guessed into alerting).
    """
    level = part.stock_alert_level
    if level == Level.CUSTOM:
        value = part.minimum_stock
    else:
        value = thresholds.for_tier(level)
    if value is None:
        return None
    return max(Decimal(value), ZERO)


def needs_restock(part, thresholds):
    threshold = alert_threshold(part, thresholds)
    return threshold is not None and part.current_stock <= threshold


def needs_restock_q(thresholds):
    """The same rule as needs_restock(), as a filter for ONE shop's parts."""
    def at_or_below(value):
        return Q(current_stock__lte=ZERO) | Q(current_stock__lte=value)

    return (
        (Q(stock_alert_level=Level.MAHAL) & at_or_below(thresholds.mahal))
        | (Q(stock_alert_level=Level.SEDANG) & at_or_below(thresholds.sedang))
        | (Q(stock_alert_level=Level.CEPAT_HABIS) & at_or_below(thresholds.cepat_habis))
        | (Q(stock_alert_level=Level.CUSTOM) & at_or_below(F("minimum_stock")))
    )


def needs_restock_filter(organizations):
    """
    The rule across several shops at once, each with its own numbers — for
    views whose queryset can span organizations (a super_admin sees every
    shop). With no organizations it matches nothing.
    """
    combined = Q(pk__in=[])
    for organization in organizations:
        combined |= Q(organization=organization) & needs_restock_q(
            AlertThresholds.for_organization(organization)
        )
    return combined


def sort_key(part):
    """Out of stock first, then costlier tiers, then by name."""
    return (
        part.current_stock > ZERO,
        LEVEL_ORDER.get(part.stock_alert_level, len(LEVEL_ORDER)),
        part.name.lower(),
    )


def parts_needing_restock(organization):
    """Every part of one shop that needs restocking, most urgent first."""
    thresholds = AlertThresholds.for_organization(organization)
    parts = Part.objects.filter(organization=organization).filter(needs_restock_q(thresholds))
    return thresholds, sorted(parts, key=sort_key)
