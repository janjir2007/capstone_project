"""Which companies may owe us money (Airtable task 3, migration 015).

One rule for the form's list, POST /services and backend.tools.fix_payer: the company has a contract and the
day is not after its last day. An old debt is not touched when a contract ends.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.api.models import Company


def contract_runs(company: Company | None, day: date) -> bool:
    """True when this company can get a new debt on ``day`` (the last day of the contract is included)."""
    return (company is not None and company.has_contract
            and (company.contract_end is None or day <= company.contract_end))


def contract_companies(session: Session, day: date) -> list[Company]:
    """Companies with a running contract, by name."""
    rows = session.scalars(select(Company).where(Company.has_contract).order_by(Company.name)).all()
    return [company for company in rows if contract_runs(company, day)]
