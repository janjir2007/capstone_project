"""Correct a wrong payer of one saved service (Airtable task 3). The app itself cannot change it.

    docker compose -f docker-compose.prod.yml exec api python -m backend.tools.fix_payer show "<plate>"
    ... fix_payer driver <service id> [--phone <driver phone>]
    ... fix_payer company <service id> --company "<company>" --name "<approver>" --position "<job>" --phone <approver phone>

Safe by default: ``driver`` and ``company`` only SHOW what would change. Add --yes to save it. The same rules as
in the app apply (contract on the service's own day, all three approver fields, a phone for a debt). Price,
payment and everything else stay. The old values are kept in the table payer_changes.
"""

from __future__ import annotations

import argparse
import json
import sys

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from backend.api.config import load_settings
from backend.api.contracts import contract_runs
from backend.api.db import create_db_engine
from backend.api.history import service_records
from backend.api.models import ServiceRecord, Vehicle
from backend.api.routers.services import find_company
from backend.common.input_checks import clean_plate, debt_problems, normalize_phone, phone_problem

FIELDS = ("payer", "payer_company_id", "approved_by_name", "approved_by_position", "approved_by_phone", "driver_phone")


class PayerError(Exception):
    """The correction is not allowed; the message says why. Nothing was changed."""


def snapshot(record: ServiceRecord) -> dict[str, object]:
    return {name: getattr(record, name) for name in FIELDS}


def describe(record: ServiceRecord) -> str:
    """One line: id, day, price, paid or not, who pays."""
    price = "no price" if record.total_mnt is None else f"{record.total_mnt:,} MNT".replace(",", " ")  # with filters
    paid = "paid" if record.paid_at is not None or record.total_mnt == 0 else "NOT paid"
    if record.payer is None:
        who = "old service, no payer"
    elif record.payer == "driver":
        who = f"driver {record.driver_phone or '(no phone)'}"
    else:
        who = (f"company {record.payer_company.name}, approved by {record.approved_by_name} "
               f"({record.approved_by_position}, {record.approved_by_phone})")
    return f"#{record.id}  {record.service_date}  {price}  {paid}  payer: {who}"


def good_phone(raw: str | None) -> str | None:
    if raw is None:
        return None
    if phone_problem(raw) is not None:
        raise PayerError(f"{raw} is not a phone number that can be called")
    return normalize_phone(raw)


def change_payer(session: Session, service_id: int, payer: str, *, phone: str | None = None, company: str | None = None,
                 name: str | None = None, position: str | None = None) -> tuple[str, str]:
    """Set the new payer on the record and log it; returns the line before and after. The caller commits or
    rolls back. ``phone`` = the driver's (payer driver, only if missing) or the approver's (payer company)."""
    record = session.get(ServiceRecord, service_id, with_for_update=True)
    if record is None:
        raise PayerError(f"no service #{service_id}")
    if record.payer is None:
        raise PayerError(f"service #{service_id} was saved before the debt rules and has no payer")
    before, old = describe(record), snapshot(record)
    phone = good_phone(phone)
    if payer == "driver":
        record.payer_company = None
        record.payer_company_id = None
        record.approved_by_name = record.approved_by_position = record.approved_by_phone = None
        if phone is not None and record.driver_phone not in (None, phone):
            raise PayerError("this service already has another driver phone; leave out --phone")
        record.driver_phone = record.driver_phone or phone
    else:
        found = find_company(session, company or "")
        if not contract_runs(found, record.service_date):
            raise PayerError(f"«{company}» had no running contract on {record.service_date}")
        record.payer_company, record.payer_company_id = found, found.id
        record.approved_by_name = (name or "").strip() or None
        record.approved_by_position = (position or "").strip() or None
        record.approved_by_phone = phone
    record.payer = payer
    # A paid service without a price is fine here: only the payer is being corrected.
    paid = record.paid_at is not None
    price = (record.price_mnt or 0) if paid else record.price_mnt
    problems = debt_problems(paid=paid, price_mnt=price, filters_mnt=record.filters_mnt, **snapshot(record))
    if problems:
        raise PayerError(" ".join(problems))
    if snapshot(record) == old:
        raise PayerError("this is already the payer")
    session.execute(text("INSERT INTO payer_changes (service_id, before, after) "
                         "VALUES (:id, CAST(:before AS jsonb), CAST(:after AS jsonb))"),
                    {"id": record.id, "before": json.dumps(old, ensure_ascii=False),
                     "after": json.dumps(snapshot(record), ensure_ascii=False)})
    return before, describe(record)


def show(session: Session, plate: str) -> list[str]:
    """The truck's services, newest first."""
    vehicles = session.scalars(select(Vehicle).where(Vehicle.plate_normalized == clean_plate(plate)[0])).all()
    return [describe(r) for v in vehicles for r in service_records(session, v.id)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("show", help="the services of one truck, with their ids").add_argument("plate")
    driver = commands.add_parser("driver", help="the driver pays")
    company = commands.add_parser("company", help="a company with a contract pays")
    for sub in (driver, company):
        sub.add_argument("service_id", type=int)
        sub.add_argument("--yes", action="store_true", help="save it (without this: only show)")
    driver.add_argument("--phone", help="driver phone, when the service has none")
    for option in ("--company", "--name", "--position", "--phone"):
        company.add_argument(option, required=True)
    args = parser.parse_args(argv)
    with Session(create_db_engine(load_settings().database_url)) as session:
        if args.command == "show":
            print("\n".join(show(session, args.plate)) or "no truck with this plate")
            return 0
        extra = {} if args.command == "driver" else {"company": args.company, "name": args.name,
                                                     "position": args.position}
        try:
            before, after = change_payer(session, args.service_id, args.command, phone=args.phone, **extra)
        except PayerError as exc:
            session.rollback()
            print(f"fix_payer: {exc}; nothing changed", file=sys.stderr)
            return 1
        print(f"before: {before}\nafter:  {after}")
        if not args.yes:
            session.rollback()
            print("NOT saved: this was only a preview. Run it again with --yes to save.")
            return 0
        session.commit()
        print("saved")
    return 0


if __name__ == "__main__":
    sys.exit(main())
