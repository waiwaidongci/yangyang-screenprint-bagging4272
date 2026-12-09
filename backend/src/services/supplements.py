"""Create a supplement review without touching the already released handoff.

The released run keeps its original ID and its own review.  A supplement does
three things in one transaction:

1. validates the return receipts against the released observation batch;
2. stores an internal merged batch plus one candidate run for the next review;
3. computes and saves a per-screen reconciliation that can be read back
   immediately, even while the candidate run is still queued.

Review (and therefore publication) is still gated by the existing reviewer
endpoint on the *candidate* run.  The old handoff is never rewritten, so a
downstream shift reading the original release ID sees exactly what it had.

Concurrency: identical content or a repeated idempotency key produces one
supplement and one candidate run.  A later, different supplement supersedes the
earlier active one.  The whole submission holds a per-base transaction lock, so
concurrent writers serialise into a single usable conclusion.
"""
import hashlib
import json

from src.cache import wake_worker
from src.database import pool
from src.domain.algorithm import evaluate
from src.domain.contract import Parameters
from src.domain.supplement import merge_rows, reconcile
from src.enums import RunState, Verdict
from src.errors import Problem
from src.models import audit, datasets, reviews, runs, supplements
from src.schemas.runs import RunInput


def _checksum(rows):
    return hashlib.sha256(
        json.dumps(rows, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _content_key(base_run_id, parameters, rows):
    return hashlib.sha256(
        json.dumps({"base_run_id": str(base_run_id), "parameters": parameters.model_dump(), "rows": rows},
                   sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


def _require_base(conn, base_run_id):
    run = runs.retrieve(conn, base_run_id)
    if run is None:
        raise Problem(404, "run_missing", "Base run was not found.")
    return run


def _require_released(conn, run):
    if run["state"] != RunState.SUCCEEDED:
        raise Problem(409, "base_not_complete", "Supplement requires a successful base run.")
    review = reviews.retrieve(conn, run["id"])
    if review is None or review["verdict"] != Verdict.APPROVE:
        raise Problem(409, "base_not_released", "Supplement requires an approved base run.")


def _supervisable_active(conn, base_run_id):
    """Return the in-flight supplement, or None once its candidate has been reviewed.

    The candidate run row is locked so a concurrent approval cannot complete
    between this check and the supersede write.  A reviewed candidate is never
    superseded.
    """
    active = supplements.active_for_base(conn, base_run_id)
    if active is None:
        return None
    conn.execute("SELECT id FROM runs WHERE id=%s FOR UPDATE", (active["candidate_run_id"],))
    if reviews.retrieve(conn, active["candidate_run_id"]) is not None:
        return None
    candidate = runs.retrieve(conn, active["candidate_run_id"])
    if candidate is None or candidate["state"] == RunState.FAILED:
        return None
    return supplements.retrieve(conn, active["id"])


def _require_current(conn, run):
    """Anchor a new supplement on the newest approved release of this base.

    Once a supplement of this base is approved, that candidate becomes the
    release downstream works from; extending the older run would fork the
    handoff.  Rejected candidates do not become a baseline, so the original
    approved run stays current until a newer one is approved.
    """
    approved = supplements.approved_for_base(conn, run["id"])
    if approved is not None and approved["candidate_run_id"] != run["id"]:
        raise Problem(
            409, "base_superseded",
            f"Choose the latest approved release {approved['candidate_run_id']} as the base instead.",
        )


def _load_base(conn, run):
    dataset = datasets.retrieve(conn, run["dataset_id"])
    if dataset is None:
        raise Problem(409, "base_dataset_mismatch", "The released observation batch is missing.")
    if _checksum(dataset["rows"]) != dataset["checksum"]:
        raise Problem(409, "base_dataset_mismatch", "The released observation batch changed after release.")
    if run["report"] is None or run["report"].get("dataset_sha256") != dataset["checksum"]:
        raise Problem(409, "base_dataset_mismatch", "The released run does not match its observation batch.")
    return dataset, dataset["rows"]


def _validate(returns, merge_info, base_rows):
    pending = {row["id"] for row in base_rows if not row["observed"]}
    known = {row["id"] for row in base_rows}
    for row in returns:
        if row["observed"] != 1:
            raise Problem(422, "invalid_returns", f"Return receipt {row['id']} must be an observed measurement.")
        if row["id"] not in pending and row["id"] not in known:
            raise Problem(422, "invalid_returns",
                          f"Return receipt {row['id']} does not identify a pending sheet in the released batch.")
    if not merge_info["return_ids"]:
        raise Problem(422, "invalid_returns", "At least one return receipt is required.")


def _conclusion(supplement, candidate, candidate_review):
    if supplement["superseded_by"] is not None:
        return "superseded", False
    if candidate is None or candidate["state"] == RunState.FAILED:
        return "rejected", False
    if candidate_review is not None:
        return ("approved", True) if candidate_review["verdict"] == Verdict.APPROVE else ("rejected", False)
    return "pending_review", True


def _payload(conn, supplement, include_sheets):
    report = supplement["report"]
    candidate = runs.retrieve(conn, supplement["candidate_run_id"])
    review = reviews.retrieve(conn, supplement["candidate_run_id"])
    conclusion, active = _conclusion(supplement, candidate, review)
    body = {
        "id": supplement["id"],
        "base_run_id": supplement["base_run_id"],
        "candidate_run_id": supplement["candidate_run_id"],
        "candidate_state": candidate["state"] if candidate else RunState.FAILED,
        "conclusion": conclusion,
        "active": active,
        "superseded_by": str(supplement["superseded_by"]) if supplement["superseded_by"] else None,
        "base_dataset_sha256": report["base_dataset_sha256"],
        "dataset_sha256": report["dataset_sha256"],
        "checksum": report["checksum"],
        "totals": report["totals"],
        "created_at": supplement["created_at"],
    }
    if include_sheets:
        body["merge"] = report["merge"]
        body["sheets"] = report["sheets"]
    return body


def _respond(conn, supplement, include_sheets):
    return _payload(conn, supplement, include_sheets)


def _existing(conn, base_run_id, actor_id, request_key, content_key):
    """Return a reusable reply for a repeated request, or None to proceed.

    A request key always identifies the same body.  An identical body sent with a
    different key also settles on the existing live supplement.  If that content
    was superseded by a newer submission, the repeat is refused with a pointer to
    the replacement: resubmitting older receipts would silently drop the newer
    evidence, and the retry must not fork a second live conclusion.
    """
    if request_key is not None:
        existing = supplements.by_request_key(conn, actor_id, request_key)
        if existing is not None:
            if existing["content_key"] != content_key:
                raise Problem(409, "request_key_conflict", "Use a different idempotency key for this supplement.")
            if existing["superseded_by"] is not None:
                raise Problem(409, "supplement_superseded",
                              f"This request was replaced by supplement {existing['superseded_by']}; read that one.")
            return _respond(conn, existing, False)
    duplicate = supplements.find_content(conn, base_run_id, content_key)
    if duplicate is not None:
        if duplicate["superseded_by"] is not None:
            raise Problem(409, "supplement_superseded",
                          f"This content was replaced by supplement {duplicate['superseded_by']}; read that one.")
        return _respond(conn, duplicate, False)
    return None


def create(base_run_id, actor_id, data, request_key):
    """Submit return receipts; a repeated request or identical content settles once."""
    returns = [row.model_dump() for row in data.returns]
    parameters = data.parameters
    content_key = _content_key(base_run_id, parameters, returns)
    with pool.connection() as conn:
        base_run = _require_base(conn, base_run_id)
        _require_released(conn, base_run)
        reply = _existing(conn, base_run_id, actor_id, request_key, content_key)
        if reply is not None:
            return reply

        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"supplement:{base_run_id}",))
        reply = _existing(conn, base_run_id, actor_id, request_key, content_key)
        if reply is not None:
            return reply
        # Re-check after the lock so a concurrent approved/rejected supplement is visible.
        _require_current(conn, base_run)

        _, base_rows = _load_base(conn, base_run)
        try:
            merged, merge_info = merge_rows(base_rows, returns)
        except ValueError as error:
            raise Problem(422, "invalid_returns", str(error)) from None
        _validate(returns, merge_info, base_rows)
        try:
            candidate_result = evaluate(merged, Parameters.model_validate(parameters.model_dump()))
        except ValueError as error:
            raise Problem(422, "invalid_returns", str(error)) from None
        candidate_snapshot = {"artifact": {"records": candidate_result["records"]}}
        sheets, totals = reconcile(base_run["report"], candidate_snapshot, merge_info, returns)

        active = _supervisable_active(conn, base_run_id)
        # The candidate row is now locked.  If its reviewer committed first, this
        # base is no longer current and a second live conclusion for it is refused.
        _require_current(conn, base_run)
        merged_checksum = _checksum(merged)
        merged_dataset, dataset_created = datasets.insert(
            conn, f"supplement-{base_run_id}-{content_key[:16]}", merged_checksum, merged,
            actor_id, internal=True,
        )
        if not dataset_created and merged_dataset["checksum"] != merged_checksum:
            raise Problem(409, "supplement_conflict", "Supplement storage collided with different content.")
        candidate_run, candidate_created = runs.enqueue(
            conn, RunInput(dataset_id=merged_dataset["id"], parameters=parameters),
            actor_id, None, supplement_of=base_run_id, supplement_key=content_key,
        )
        merge_info = {**merge_info,
                      "carry_forward": totals["carry_forward"], "revised": totals["revised"]}
        supplement = supplements.insert(
            conn, base_run_id, base_run["dataset_id"], merged_dataset["id"], candidate_run["id"],
            actor_id, request_key, content_key, returns,
            {
                "base_dataset_sha256": base_run["report"]["dataset_sha256"],
                "dataset_sha256": merged_checksum,
                "checksum": content_key,
                "merge": merge_info,
                "totals": totals,
                "sheets": sheets,
            },
        )
        if active is not None:
            conn.execute("UPDATE supplements SET superseded_by=%s WHERE id=%s",
                         (supplement["id"], active["id"]))
            audit.record(conn, actor_id, "supplement.superseded", active["id"],
                         {"replacement": str(supplement["id"])})
        audit.record(conn, actor_id, "supplement.submitted", supplement["id"],
                     {"base_run_id": str(base_run_id), "candidate_run_id": str(candidate_run["id"]),
                      "content_key": content_key,
                      "supersedes": str(active["id"]) if active else None,
                      "reused_dataset": not dataset_created, "reused_candidate": not candidate_created})
        reply = _respond(conn, supplement, False)
        wake = candidate_created
    if wake:
        wake_worker()
    return reply


def read(supplement_id, include_sheets=True):
    with pool.connection() as conn:
        supplement = supplements.retrieve(conn, supplement_id)
        if supplement is None:
            raise Problem(404, "supplement_missing", "Supplement was not found.")
        return _respond(conn, supplement, include_sheets)


def latest(base_run_id):
    with pool.connection() as conn:
        run = _require_base(conn, base_run_id)
        return [_respond(conn, row, False) for row in supplements.latest_for_base(conn, run["id"])]


def sheet_page(supplement_id, disposition, limit, offset):
    record = read(supplement_id, include_sheets=True)
    rows = record["sheets"]
    if disposition is not None:
        rows = [row for row in rows if row["disposition"] == disposition]
    return {
        **{key: record[key] for key in ("id", "base_run_id", "candidate_run_id", "conclusion",
                                        "active", "superseded_by", "checksum", "totals")},
        "total": len(rows),
        "offset": offset,
        "items": rows[offset:offset + limit],
    }
