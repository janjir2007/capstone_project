"""GET /products/filters — the filters that can be chosen on the service form (Airtable task 5).

Our own copy: this never asks Airtable, so it works when Airtable is down (backend/airtable/products.py).
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.db import get_session
from backend.api.items import FILTER_CATEGORY
from backend.api.models import Product
from backend.api.schemas import FilterOut, FiltersOut

router = APIRouter(tags=["products"])


@router.get("/products/filters", response_model=FiltersOut)
def list_filters(session: Annotated[Session, Depends(get_session)]) -> FiltersOut:
    """The filters we stock, by name, and when the list was last copied."""
    rows = session.scalars(select(Product).where(Product.active, Product.category == FILTER_CATEGORY)
                           .order_by(Product.name, Product.code)).all()
    return FiltersOut(updated_at=max((r.updated_at for r in rows), default=None),
                      filters=[FilterOut.model_validate(r) for r in rows])
