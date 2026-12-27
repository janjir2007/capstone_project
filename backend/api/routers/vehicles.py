"""Vehicle lookup and vehicle card (task 4.2).

GET /vehicles/lookup?q=          plate, fleet number or phone -> matching vehicle cards
GET /vehicles/search?q=&limit=   dashboard: any part of plate / fleet no / company / phone -> rows (task 9.1)
GET /vehicles/{id}               one vehicle card
GET /vehicles/{id}/prediction    next oil change only (task 4.3)

The card = last service (pre-fills the recording form), usual liters, full
history, service count, today's segment and the prediction (task 4.3; null
when the model is not loaded).
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from backend.api.clock import get_now, get_today
from backend.api.config import payment_due_hours, reminder_rules
from backend.api.db import get_session
from backend.api.history import (driver_readings, pace_out, records_as_of, schedule_of, service_records, to_visit,
                             visits_oldest_first)
from backend.api.matching import clean_company_name, company_key, fleet_no_key, search_matches
from backend.api.models import OdometerReading, ServiceRecord, Vehicle
from backend.api.payments import manual_payment
from backend.api.prediction import Predictor
from backend.api.reminders import segment_of
from backend.api.schemas import (CompanyOut, LookupResult, PaymentStatus, PredictionOut, ReadingOut, Route, SearchOptions,
                             Segment, ServiceOut, VehicleCard, VehicleRow, VehicleSearch, normalize_phone)
from backend.common.plates import normalize_plate

router = APIRouter(prefix="/vehicles", tags=["vehicles"])
CARD_READINGS = 5  # newest meter readings on the card (9.14a)



def get_predictor(request: Request) -> Predictor | None:
    """FastAPI dependency: the model loaded at startup (None if its files were missing)."""
    return getattr(request.app.state, "predictor", None)


SessionDep = Annotated[Session, Depends(get_session)]
TodayDep = Annotated[date, Depends(get_today)]
NowDep = Annotated[datetime, Depends(get_now)]
PredictorDep = Annotated[Predictor | None, Depends(get_predictor)]


def usual_liters(liters_newest_first: Sequence[Decimal]) -> Decimal | None:
    """Most frequent oil amount; on a tie, the one used most recently.

    The mode (not the mean) because a truck's sump size is fixed: one odd
    top-up should not shift the 'usual' value to a number never actually used.
    """
    if not liters_newest_first:
        return None
    counts = Counter(liters_newest_first)
    best = max(counts.values())
    return next(value for value in liters_newest_first if counts[value] == best)


def predict(predictor: Predictor | None, vehicle_id: int, records: Sequence[ServiceRecord],
            today: date) -> PredictionOut | None:
    """Prediction for the card; None without model or without services."""
    if predictor is None or not records:
        return None
    return PredictionOut.model_validate(predictor.predict(vehicle_id, visits_oldest_first(records), today),
                                        from_attributes=True)


def service_out(record: ServiceRecord, now: datetime, due_hours: int) -> ServiceOut:
    """One service for the API, with its manual payment fields (task 9.16b; was Artlab, 9.6b-4).
    price_mnt / paid_at / marked_unpaid_at are read from the record; status + amount + since are computed."""
    pay = manual_payment(record, now, due_hours)
    return ServiceOut.model_validate(record).model_copy(update={
        "payment_status": pay.payment_status, "amount_due": None if pay.amount_due is None else float(pay.amount_due),
        "unpaid_since": pay.unpaid_since})


def build_card(session: Session, vehicle: Vehicle, today: date, predictor: Predictor | None = None,
               now: datetime | None = None) -> VehicleCard:
    """Assemble the vehicle card from the vehicle row and its service records.
    ``now`` (9.16b): the moment the payment status is computed for; None = the real clock."""
    records = service_records(session, vehicle.id)
    now = get_now() if now is None else now
    due_hours = payment_due_hours()
    history = [service_out(record, now, due_hours) for record in records]
    liters = usual_liters([record.liters for record in records])
    prediction = predict(predictor, vehicle.id, records, today)
    # One rule everywhere (backend/api/reminders.py): at_risk = AT_RISK_DAYS (150)+ days since the latest service.
    segment = segment_of(len(records), records[0].service_date, today, reminder_rules()) if records else None
    # 9.14a: km/day + next due day of the latest service, and the newest readings (every source)
    plan = schedule_of(list(reversed(records)), driver_readings(session, [vehicle.id]).get(vehicle.id, []),
                       reminder_rules())
    readings = session.scalars(select(OdometerReading).where(OdometerReading.vehicle_id == vehicle.id)
                               .order_by(OdometerReading.reading_date.desc(), OdometerReading.id.desc())
                               .limit(CARD_READINGS)).all()
    return VehicleCard(
        id=vehicle.id,
        identifier_type=vehicle.identifier_type,
        identifier=vehicle.identifier,
        plate_normalized=vehicle.plate_normalized,
        vehicle_model=vehicle.vehicle_model,
        company=CompanyOut.model_validate(vehicle.company),
        service_count=len(history),
        segment=segment,
        usual_liters=None if liters is None else float(liters),
        last_service=history[0] if history else None,
        history=history,
        prediction=prediction,
        pace=None if plan is None else pace_out(plan),
        readings=[ReadingOut.model_validate(r) for r in readings],
    )


def vehicles_by_phone(session: Session, phone: str) -> Sequence[Vehicle]:
    """Every vehicle this phone ever appeared on (drivers change trucks, D-004).

    Newest service first, like the lookup_by_phone example query.
    """
    last_service = (
        select(ServiceRecord.vehicle_id, func.max(ServiceRecord.service_date).label("last_date"))
        .group_by(ServiceRecord.vehicle_id)
        .subquery()
    )
    used_phone = select(ServiceRecord.vehicle_id).where(ServiceRecord.driver_phone == phone)
    return session.scalars(
        select(Vehicle)
        .join(last_service, last_service.c.vehicle_id == Vehicle.id)
        .where(Vehicle.id.in_(used_phone))
        .order_by(last_service.c.last_date.desc(), Vehicle.id)
    ).all()


def vehicles_by_plate(session: Session, plate_normalized: str) -> Sequence[Vehicle]:
    """The vehicle with this normalized plate (0 or 1: the column is unique)."""
    return session.scalars(select(Vehicle).where(Vehicle.plate_normalized == plate_normalized)).all()


def vehicles_by_fleet_no(session: Session, query: str) -> list[Vehicle]:
    """Fleet trucks whose number matches ignoring case and spaces (task 4.2b).

    Fleet numbers are unique only per company (D-005), so "HT-12" can return
    several trucks. Compared in Python (see backend/api/matching.py).
    """
    key = fleet_no_key(query)
    fleet = session.scalars(
        select(Vehicle).where(Vehicle.identifier_type == "fleet_no").order_by(Vehicle.id)
    ).all()
    return [vehicle for vehicle in fleet if fleet_no_key(vehicle.identifier) == key]


@router.get("/lookup", response_model=LookupResult)
def lookup(
    session: SessionDep,
    today: TodayDep,
    predictor: PredictorDep,
    now: NowDep,
    q: Annotated[str, Query(min_length=1, description="Plate or fleet number (any spacing/case) or 8-digit phone")],
) -> LookupResult:
    """Find vehicles by plate, fleet number or driver phone.

    If ``q`` is a valid phone (8 digits, +976 optional) it is searched as a
    phone. Otherwise it is searched as a plate AND as a fleet number (the
    oil changer does not have to say which): plate matches come first.
    match_type is "fleet_no" only when every match is a fleet number; with no
    match it stays "plate". Plates never consist of digits only, so a plate
    and a phone cannot be confused. No match -> 200 with an empty list (the
    app then opens the new-vehicle form), not 404: an empty search is normal.
    """
    try:
        phone = normalize_phone(q)
    except ValueError:
        phone = None

    if phone is not None:
        match_type, normalized, vehicles = "phone", phone, vehicles_by_phone(session, phone)
    else:
        try:
            plate = normalize_plate(q)
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "q is blank") from exc
        by_plate = vehicles_by_plate(session, plate)
        by_fleet_no = vehicles_by_fleet_no(session, q)
        vehicles = [*by_plate, *by_fleet_no]
        match_type = "fleet_no" if by_fleet_no and not by_plate else "plate"
        normalized = fleet_no_key(q) if match_type == "fleet_no" else plate

    return LookupResult(
        query=q,
        match_type=match_type,
        normalized=normalized,
        vehicles=[build_card(session, vehicle, today, predictor, now) for vehicle in vehicles],
    )


@dataclass(frozen=True)
class SearchFilters:
    """Dashboard filters (task 9.1 step 2). None = not used.

    company_id filters the truck; the other four filter SERVICES: a truck stays when at least
    one of its services passes all of them (e.g. "came in October with 15W-40").
    """

    date_from: date | None = None
    date_to: date | None = None
    company_id: int | None = None
    route: str | None = None
    oil_grade: str | None = None
    # Task 9.6b-4 / 9.16b: service filter on the payment status; `payments` = {service_id: status} of the run.
    payment_status: str | None = None
    payments: dict[int, str | None] = field(default_factory=dict)
    # Task 9.12-1: the truck's segment today (same rule as the row's `segment`); a truck filter like company_id.
    segment: str | None = None

    def service_passes(self, record: ServiceRecord) -> bool:
        """One service inside the date range (both ends included), on the route, with the oil grade
        and the payment status. Oil grade is compared like company names: case and extra spaces ignored."""
        return ((self.date_from is None or record.service_date >= self.date_from)
                and (self.date_to is None or record.service_date <= self.date_to)
                and (self.route is None or record.route == self.route)
                and (self.oil_grade is None or company_key(record.oil_grade) == company_key(self.oil_grade))
                and (self.payment_status is None or self.payments.get(record.id) == self.payment_status))

    def passing_services(self, records: Sequence[ServiceRecord]) -> list[ServiceRecord]:
        """The services that pass the service filters (all of them when none is used)."""
        return [r for r in records if self.service_passes(r)]

    def vehicle_passes(self, vehicle: Vehicle, records: Sequence[ServiceRecord]) -> bool:
        if self.company_id is not None and vehicle.company_id != self.company_id:
            return False
        uses_services = any(v is not None for v in (self.date_from, self.date_to, self.route, self.oil_grade,
                                                    self.payment_status))
        return not uses_services or any(self.service_passes(r) for r in records)


def search_options(vehicles: Sequence[Vehicle], records: dict[int, list[ServiceRecord]]) -> SearchOptions:
    """Choices for the filter lists, from the WHOLE database (they do not shrink while filtering):
    companies by name, oil grades as stored (first spelling of each case-insensitive key)."""
    companies = {v.company.id: v.company for v in vehicles}
    grades: dict[str, str] = {}
    for rows in records.values():
        for r in rows:
            grades.setdefault(company_key(r.oil_grade), clean_company_name(r.oil_grade))
    return SearchOptions(
        companies=[CompanyOut.model_validate(c) for c in sorted(companies.values(), key=lambda c: company_key(c.name))],
        oil_grades=sorted(grades.values(), key=str.casefold),
    )


def search_rows(session: Session, query: str, today: date, predictor: Predictor | None,
                filters: SearchFilters = SearchFilters(),
                with_services: bool = False, now: datetime | None = None) -> tuple[list[VehicleRow], SearchOptions]:
    """Every truck matching ``query`` (blank = all) and ``filters``, newest service first (task 9.1),
    plus the filter choices.

    Matching is done in Python (backend/api/matching.py, D-043: Cyrillic casefold does not depend on
    the database locale). Read only: one query for vehicles + companies, one for all services
    (records_as_of, the same rows GET /stats/segments reads), predictions in one Ridge call.
    """
    vehicles = session.scalars(select(Vehicle).options(selectinload(Vehicle.company))).all()
    records = records_as_of(session, today)  # {vehicle_id: services oldest first}
    now = get_now() if now is None else now
    due_hours = payment_due_hours()
    # 9.16b: every service's payment, computed once (the filter and the rows use the same answers)
    paid = {r.id: service_out(r, now, due_hours) for rows_ in records.values() for r in rows_}
    filters = replace(filters, payments={sid: out.payment_status for sid, out in paid.items()})
    rows: list[tuple[Vehicle, list[str]]] = []
    rules = reminder_rules()
    for vehicle in vehicles:
        own = records.get(vehicle.id, [])
        if not filters.vehicle_passes(vehicle, own):
            continue
        if filters.segment is not None and (
                not own or segment_of(len(own), own[-1].service_date, today, rules) != filters.segment):
            continue
        phones = {r.driver_phone for r in own if r.driver_phone}
        matched = search_matches(query, vehicle.identifier_type, vehicle.identifier, vehicle.plate_normalized,
                                 vehicle.company.name, phones)
        if matched or not query.strip():
            rows.append((vehicle, matched))

    histories = {v.id: [to_visit(r) for r in records[v.id]] for v, _ in rows if v.id in records}
    predictions = predictor.predict_many(histories, today) if predictor is not None else {}
    out = []
    for vehicle, matched in rows:
        own = records.get(vehicle.id, [])
        prediction = predictions.get(vehicle.id)
        out.append(VehicleRow(
            id=vehicle.id,
            identifier_type=vehicle.identifier_type,
            identifier=vehicle.identifier,
            vehicle_model=vehicle.vehicle_model,
            company=CompanyOut.model_validate(vehicle.company),
            service_count=len(own),
            last_service=paid[own[-1].id] if own else None,
            segment=segment_of(len(own), own[-1].service_date, today, rules) if own else None,
            status=prediction.status if prediction else None,
            days_left=prediction.days_left if prediction else None,
            matched_on=matched,
            services=[paid[r.id] for r in reversed(filters.passing_services(own))]
            if with_services else None,
        ))
    # Newest service first; trucks without a service last; id keeps the order stable.
    out.sort(key=lambda row: (row.last_service is not None,
                              row.last_service.service_date if row.last_service else date.min, row.id), reverse=True)
    return out, search_options(vehicles, records)


@router.get("/search", response_model=VehicleSearch)
def search(
    session: SessionDep,
    today: TodayDep,
    predictor: PredictorDep,
    now: NowDep,
    q: Annotated[str, Query(max_length=100, description="Plate, fleet number, company or phone — any part. "
                                                        "Blank = every truck")] = "",
    limit: Annotated[int, Query(ge=1, le=1000, description="Rows returned (total counts all matches)")] = 200,
    date_from: Annotated[date | None, Query(description="Has a service on or after this day")] = None,
    date_to: Annotated[date | None, Query(description="Has a service on or before this day")] = None,
    company_id: Annotated[int | None, Query(description="Owner company (id from options.companies)")] = None,
    route: Annotated[Route | None, Query(description="Has a service on this route")] = None,
    oil_grade: Annotated[str | None, Query(max_length=50, description="Has a service with this oil grade "
                                                                      "(case and spaces ignored)")] = None,
    with_services: Annotated[bool, Query(description="Add each truck's services that pass the filters "
                                                     "(one Excel row per service)")] = False,
    payment_status: Annotated[PaymentStatus | None, Query(description="Has a service with this payment status "
                                                                      "(task 9.16b: paid · unpaid · pending; "
                                                                      "paid_later / unknown match nothing)")] = None,
    segment: Annotated[Segment | None, Query(description="Truck's segment today (task 9.12-1): new · returning · "
                                                          "loyal · at_risk, the same rule as each row's segment")] = None,
) -> VehicleSearch:
    """Dashboard search (task 9.1): trucks whose plate, fleet number, company or any driver phone
    CONTAINS ``q``, narrowed by the filters. The service filters (dates, route, oil grade) must all
    hold for ONE service of the truck. Read only. Unlike /lookup (one exact truck for the oil
    changer) this is for browsing the database. Declared before /{vehicle_id} so "search" is not
    read as an id. 422 when date_from is after date_to.
    """
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "date_from is after date_to")
    filters = SearchFilters(date_from, date_to, company_id, route, (oil_grade or "").strip() or None, payment_status,
                            segment=segment)
    rows, options = search_rows(session, q, today, predictor, filters, with_services, now)
    return VehicleSearch(query=q, total=len(rows), vehicles=rows[:limit], options=options)


@router.get("/{vehicle_id}", response_model=VehicleCard)
def get_vehicle(vehicle_id: int, session: SessionDep, today: TodayDep, predictor: PredictorDep,
                now: NowDep) -> VehicleCard:
    """The vehicle card. 404 if the id does not exist."""
    vehicle = session.get(Vehicle, vehicle_id)
    if vehicle is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"vehicle {vehicle_id} not found")
    return build_card(session, vehicle, today, predictor, now)


@router.get("/{vehicle_id}/prediction", response_model=PredictionOut)
def get_prediction(vehicle_id: int, session: SessionDep, today: TodayDep, predictor: PredictorDep) -> PredictionOut:
    """Next oil change after the vehicle's newest service.

    404 unknown vehicle or no service yet; 503 if the model files were not loaded.
    """
    if predictor is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "prediction model not loaded")
    if session.get(Vehicle, vehicle_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"vehicle {vehicle_id} not found")
    result = predict(predictor, vehicle_id, service_records(session, vehicle_id), today)
    if result is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"vehicle {vehicle_id} has no service yet")
    return result
