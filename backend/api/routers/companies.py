"""GET /companies/with-contract — companies that can be chosen as the payer (Airtable task 3).

Read only: contracts are set on the server with backend.tools.company_contract, because everyone in the app
shares one password.
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from backend.api.clock import get_today
from backend.api.contracts import contract_companies
from backend.api.db import get_session
from backend.api.schemas import CompanyOut

router = APIRouter(tags=["companies"])


@router.get("/companies/with-contract", response_model=list[CompanyOut])
def companies_with_contract(session: Annotated[Session, Depends(get_session)],
                            today: Annotated[date, Depends(get_today)]) -> list[CompanyOut]:
    """Companies whose contract runs today, by name. A company whose contract ended is left out."""
    return [CompanyOut.model_validate(company) for company in contract_companies(session, today)]
