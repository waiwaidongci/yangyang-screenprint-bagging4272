from typing import Annotated

from fastapi import APIRouter, Depends, Query

from src.cache import client
from src.database import pool
from src.domain import contract, decision
from src.enums import Role
from src.models import audit
from src.principal import require


router = APIRouter(tags=["Operations"])


SUPPLEMENT_RULE = {
    "endpoint": "/api/runs/{run_id}/supplements",
    "base_requirement": "the base run must succeed and be approved",
    "release_immutability": "the original release ID stays readable and unchanged",
    "candidate_review": "the merged run enters the next review as a separate candidate",
    "sheet_dispositions": ["carry_forward", "revised"],
    "reason_codes": ["new_observation", "added_sheet", "removed_from_release",
                     "portion_changed", "inspection_changed", "prepared_volume_changed"],    "deduplication": "identical content per base and a repeated Idempotency-Key settle once",
    "supersede": "a newer supplement supersedes the earlier un-reviewed one",
}


@router.get("/healthz")
def health():
    with pool.connection() as conn:
        conn.execute("SELECT 1").fetchone()
    client.ping()
    return {"status": "healthy", "project": contract.SLUG, "postgres": "ready", "redis": "ready"}


@router.get("/api/workflow")
def workflow():
    return {
        "project": contract.SLUG, "title": contract.TITLE, "method": contract.METHOD,
        "team": contract.TEAM, "workflow": contract.WORKFLOW, "downstream": contract.DOWNSTREAM,
        "resource": f"/api/{contract.RESOURCE}", "sample_file": contract.SAMPLE_FILE,
        "observation": contract.Observation.model_json_schema(),
        "parameters": contract.Parameters.model_json_schema(),
        "handoff_rule": decision.RULE,
        "supplement_rule": SUPPLEMENT_RULE,
    }


@router.get("/api/audit")
def recent_audit(
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    _user=Depends(require(Role.REVIEWER)),
):
    with pool.connection() as conn:
        return audit.recent(conn, limit)
