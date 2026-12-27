"""Say which companies have a contract, so they can be chosen as the payer (Airtable task 3).

Everyone in the app shares one password, so this is a command on the server and not a button:

    docker compose -f docker-compose.prod.yml exec api python -m backend.tools.company_contract list
    ... company_contract on "<company>"                        no end date
    ... company_contract on "<company>" --until 2027-06-30     the last day, included
    ... company_contract off "<company>"                       no new debt from now on

``on`` adds the company when it is new, and also changes the end date (without --until: no end date).
Names are compared like the app does: capital letters and extra spaces do not matter. Old debts never change.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.clock import today_ulaanbaatar
from backend.api.config import load_settings
from backend.api.contracts import contract_runs
from backend.api.db import create_db_engine
from backend.api.matching import company_key
from backend.api.models import Company
from backend.api.routers.services import find_company, get_or_create_company

UNKNOWN_COMPANY = "Тодорхойгүй"  # the company of every truck whose owner was not asked (frontend/logic.py)


class ContractError(Exception):
    """The command cannot be done; the message says why. Nothing was changed."""


def describe(company: Company, today: date) -> str:
    """One line: name, end date, and whether it can get new debt today."""
    end = f"until {company.contract_end}" if company.contract_end else "no end date"
    return f"{company.name}: {end}" + ("" if contract_runs(company, today) else " (ENDED: no new debt)")


def set_contract(session: Session, name: str, on: bool, until: date | None, today: date) -> str:
    """Switch a contract on or off; returns what to print. The caller commits."""
    if not name.strip() or company_key(name) == company_key(UNKNOWN_COMPANY):
        raise ContractError(f"«{name}» is not a company name")
    if on and until is not None and until < today:
        raise ContractError(f"{until} is in the past (use off to end a contract)")
    company, created = find_company(session, name), False
    if company is None:
        if not on:
            raise ContractError(f"no company «{name}»")
        company, created = get_or_create_company(session, name)
    company.has_contract, company.contract_end = on, until if on else None
    if not on:
        return f"off: {company.name}. Old debts stay."
    return f"on: {describe(company, today)}" + (" (new company added)" if created else "")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="companies with a contract")
    on = commands.add_parser("on", help="this company has a contract")
    on.add_argument("name")
    on.add_argument("--until", type=date.fromisoformat, metavar="YYYY-MM-DD", help="last day of the contract")
    commands.add_parser("off", help="no contract any more").add_argument("name")
    args = parser.parse_args(argv)
    today = today_ulaanbaatar()
    with Session(create_db_engine(load_settings().database_url)) as session:
        if args.command == "list":
            rows = session.scalars(select(Company).where(Company.has_contract).order_by(Company.name)).all()
            print("\n".join(describe(c, today) for c in rows) or "no company has a contract")
            return 0
        try:
            text = set_contract(session, args.name, args.command == "on", getattr(args, "until", None), today)
        except ContractError as exc:
            print(f"company_contract: {exc}; nothing changed", file=sys.stderr)
            return 1
        session.commit()
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
