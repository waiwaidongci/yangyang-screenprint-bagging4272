from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from src.domain.contract import Observation, Parameters


class SupplementInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    returns: list[Observation] = Field(min_length=1, max_length=5000)
    parameters: Parameters = Parameters()


class SupplementSummary(BaseModel):
    id: UUID
    base_run_id: UUID
    candidate_run_id: UUID
    candidate_state: str
    conclusion: Literal["pending_review", "approved", "rejected", "superseded"]
    active: bool
    superseded_by: str | None = None
    base_dataset_sha256: str
    dataset_sha256: str
    checksum: str
    totals: dict[str, Any]
    created_at: datetime


class SupplementDetail(SupplementSummary):
    merge: dict[str, Any]
    sheets: list[dict[str, Any]]
