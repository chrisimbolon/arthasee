"""
The part price the customer agreed to (27 Dec 2026).

A part quoted at a special price on the approved estimate used to go back to
its normal selling price when the Work Order was closed. Jasa already kept its
agreed price (apps.invoicing.suggestions); parts now do too.

One rule, asked by everything that prices a part for a job:

  1. The part came from an estimate line: that line's price, also when it is 0.
  2. No recorded line (added on the WO, or approved before the link existed),
     but the same part is on the estimate:
       a. an unused estimate line with exactly this quantity decides;
       b. otherwise the estimate's price for that part, if there is only one.
          Free lines don't count here: one free unit on the estimate is no
          promise that every extra unit is free too.
  3. Otherwise there is no agreed price: None, and the caller uses the price of
     the job's price group (apps/service/pricing.py).

Read-only. This is the SELLING price. WorkOrderMaterialLine.unit_price_at_time
is the part's COST and is not touched.
"""


def _estimate_part_lines(work_order):
    estimate = getattr(work_order, "estimate", None) if work_order is not None else None
    if estimate is None:
        return []
    return list(estimate.line_items.filter(kind="part", part__isnull=False).order_by("created_at"))


def _only_price(lines):
    prices = {line.unit_price for line in lines}
    return prices.pop() if len(prices) == 1 else None


def _price_for_extra(lines):
    """Rule 2b."""
    return _only_price([line for line in lines if line.unit_price > 0])


def agreed_part_prices(work_order):
    """{part_id: price} for a part added later, on the draft invoice (rule 2b)."""
    by_part = {}
    for line in _estimate_part_lines(work_order):
        by_part.setdefault(line.part_id, []).append(line)
    prices = {part_id: _price_for_extra(lines) for part_id, lines in by_part.items()}
    return {part_id: price for part_id, price in prices.items() if price is not None}


def agreed_material_prices(work_order, material_lines):
    """{material line id: price or None}, following the rule above."""
    quoted = _estimate_part_lines(work_order)
    by_id = {line.id: line for line in quoted}
    used = {line.estimate_line_item_id for line in material_lines if line.estimate_line_item_id}

    result = {}
    for line in material_lines:
        source = by_id.get(line.estimate_line_item_id)
        if source is not None and source.part_id == line.part_id:
            result[line.id] = source.unit_price
            continue
        same_part = [q for q in quoted if q.part_id == line.part_id]
        unused = [q for q in same_part if q.id not in used and q.quantity == line.quantity]
        price = _only_price(unused)
        if price is not None:
            used.add(unused[0].id)
        else:
            price = _price_for_extra(same_part)
        result[line.id] = price
    return result
