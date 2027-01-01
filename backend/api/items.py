"""Filters of one service (Airtable task 5): the only place that writes service_items and filters_mnt."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.models import Product, ServiceItem, ServiceRecord
from backend.api.schemas import ItemIn

FILTER_CATEGORY = "Фильтр"


def unknown_codes(session: Session, items: Sequence[ItemIn]) -> list[str]:
    """Codes that were never in the list, and products that are no filter (oil). One that left it meanwhile is fine: the filter was really used."""
    codes = {i.code for i in items}
    return sorted(codes - set(session.scalars(select(Product.code).where(
        Product.code.in_(codes), Product.category == FILTER_CATEGORY))))


def save_items(session: Session, record: ServiceRecord, items: Sequence[ItemIn]) -> None:
    """Make the filters of a saved service exactly ``items`` (no commit). One that was taken off becomes
    quantity 0 and its row stays, so task 4 can send the 0 and the filter goes back into stock."""
    rows = {row.product_code: row for row in record.item_rows}
    for row in rows.values():
        row.quantity = 0
    for item in items:
        row = rows.get(item.code)
        if row is None:
            record.item_rows.append(ServiceItem(product_code=item.code, quantity=item.quantity,
                                                unit_price_mnt=item.unit_price_mnt))
        else:
            row.quantity, row.unit_price_mnt = item.quantity, item.unit_price_mnt
    record.filters_supplied = bool(items)
    record.filters_mnt = sum(i.quantity * i.unit_price_mnt for i in items)
