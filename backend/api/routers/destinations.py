"""GET /destinations — the list for the "where are you heading next?" picker (task 4.2b).

The recording form sends the chosen id as destination_id in POST /services
(D-033); the route then comes from the destination (D-039). name_mn is the
Mongolian label to show (D-040, migration 002; null -> show name).
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.db import get_session
from backend.api.models import Destination
from backend.api.schemas import DestinationOut

router = APIRouter(tags=["destinations"])


@router.get("/destinations", response_model=list[DestinationOut])
def list_destinations(session: Annotated[Session, Depends(get_session)]) -> list[DestinationOut]:
    """All destinations in seeded order (id): the list was written in a useful
    order. "Other / several / unknown" (route_category mixed) stays last, also
    after rows added by later migrations (005, task 1.6)."""
    mixed_last = Destination.route_category == "mixed"  # False sorts before True
    destinations = session.scalars(select(Destination).order_by(mixed_last, Destination.id)).all()
    return [DestinationOut.model_validate(destination) for destination in destinations]
