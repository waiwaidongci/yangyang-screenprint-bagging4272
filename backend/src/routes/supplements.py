from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query

from src.cache import write_allowed
from src.enums import Role
from src.errors import Problem
from src.principal import current_user, require
from src.schemas.supplements import SupplementDetail, SupplementInput, SupplementSummary
from src.services import supplements


base = APIRouter(prefix="/runs/{run_id}/supplements", tags=["Supplement review"])
index = APIRouter(prefix="/supplements", tags=["Supplement review"])


@base.post("", response_model=SupplementSummary, status_code=202)
def submit(
    run_id: UUID,
    data: SupplementInput,
    key: Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)] = None,
    user=Depends(require(Role.ANALYST)),
):
    """Attach return receipts to a released run without altering that release."""
    if not write_allowed(f"supplement:{user['id']}", 20):
        raise Problem(429, "supplement_limited", "Supplement quota reached.")
    return supplements.create(run_id, user["id"], data, key)


@base.get("", response_model=list[SupplementSummary])
def list_for_run(run_id: UUID, _user=Depends(current_user)):
    return supplements.latest(run_id)


@index.get("/{supplement_id}", response_model=SupplementDetail)
def detail(supplement_id: UUID, _user=Depends(current_user)):
    """Read the whole reconciliation, including every sheet's disposition."""
    return supplements.read(supplement_id, include_sheets=True)


@index.get("/{supplement_id}/sheets")
def sheets(
    supplement_id: UUID,
    disposition: Literal["carry_forward", "revised"] | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    _user=Depends(current_user),
):
    """Page through per-screen dispositions for a supplement."""
    return supplements.sheet_page(supplement_id, disposition, limit, offset)
