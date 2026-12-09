"""Merge return receipts into a released batch and settle every pending sheet.

The reconciliation is deliberately explicit: each screen from the released
handoff is either carried forward unchanged or re-judged with a reason.  The
new receipts themselves are never released directly; they only exist as
training evidence for the candidate run and must still pass the next review.
"""
from src.domain.algorithm import BATH_SINGLE_PORTION_ML

CARRY_FORWARD = "carry_forward"
REVISED = "revised"

NEW_OBSERVATION = "new_observation"
ADDED_SHEET = "added_sheet"
REMOVED_SHEET = "removed_from_release"
PORTION_CHANGED = "portion_changed"
INSPECTION_CHANGED = "inspection_changed"
PREPARED_CHANGED = "prepared_volume_changed"

COMPARED_FIELDS = ("predicted_strip_ml", "p90_strip_ml", "prepared_strip_ml")


def merge_rows(base_rows, receipts):
    """Apply observed return receipts on top of a released observation batch."""
    returns = {row["id"]: row for row in receipts}
    if len(returns) != len(receipts):
        raise ValueError("Return receipt IDs must be unique within a supplement.")
    for row in returns.values():
        if row["observed"] != 1:
            raise ValueError(f"Return receipt {row['id']} must be an observed measurement.")
    merged = []
    replaced = []
    present = set()
    for row in base_rows:
        present.add(row["id"])
        receipt = returns.get(row["id"])
        if receipt is None:
            merged.append(dict(row))
            continue
        if row["observed"]:
            raise ValueError(
                f"Return receipt {row['id']} would overwrite an already observed sample."
            )
        merged.append(dict(receipt))
        replaced.append(row["id"])
    added = sorted(set(returns) - present)
    merged.extend(dict(returns[identifier]) for identifier in added)
    if len(merged) > 5000:
        raise ValueError("The merged observation batch would exceed 5000 rows.")
    return merged, {"return_ids": sorted(returns), "added_ids": added, "replaced_ids": sorted(replaced)}


def _snapshot(record):
    if record is None:
        return None
    return {
        "bath_action": record["bath_action"],
        "review": bool(record["review"]),
        "predicted_strip_ml": record["predicted_strip_ml"],
        "p90_strip_ml": record["p90_strip_ml"],
        "prepared_strip_ml": record["prepared_strip_ml"],
    }


def _delta(before, after):
    if before is None or after is None:
        return None
    return {field: round(after[field] - before[field], 6) for field in COMPARED_FIELDS}


def _statement(identifier, disposition, reasons, before, after, measured):
    if disposition == CARRY_FORWARD:
        return (
            f"沿用旧单：{identifier} 的处置 {after['bath_action']}、复核标记 {after['review']}、"
            f"备液 {after['prepared_strip_ml']}ml 均未改变；预计耗液由 "
            f"{before['predicted_strip_ml']}ml 更新为 {after['predicted_strip_ml']}ml。"
        )
    if measured is not None:
        return (
            f"按新证据改判：{identifier} 已由回单实测 {measured}ml 替代模型估计，"
            f"不再出现在候选发布清单中。"
        )
    changes = []
    if PORTION_CHANGED in reasons:
        changes.append(f"分槽方式 {before['bath_action']}→{after['bath_action']}")
    if INSPECTION_CHANGED in reasons:
        changes.append(f"复核标记 {before['review']}→{after['review']}")
    if PREPARED_CHANGED in reasons:
        changes.append(f"备液量 {before['prepared_strip_ml']}→{after['prepared_strip_ml']}ml")
    if ADDED_SHEET in reasons:
        changes.append("新增待处置网版")
    if REMOVED_SHEET in reasons:
        changes.append("退出本次候选发布")
    return f"按新证据改判：{identifier}；" + "；".join(changes) + "。"


def reconcile(base_report, candidate_report, merge_info, measured_rows):
    """Emit one explicit line for every released screen in the union of sheets."""
    base_rows = {row["id"]: row for row in base_report["artifact"]["records"]}
    candidate_rows = {row["id"]: row for row in candidate_report["artifact"]["records"]}
    measured = {row["id"]: row["strip_ml"] for row in measured_rows}
    rows = []
    by_reason = {}
    for identifier in sorted(set(base_rows) | set(candidate_rows)):
        before = _snapshot(base_rows.get(identifier))
        after = _snapshot(candidate_rows.get(identifier))
        reasons = []
        if before is None:
            disposition = REVISED
            reasons = [ADDED_SHEET]
        elif after is None:
            disposition = REVISED
            reasons = [NEW_OBSERVATION if identifier in measured else REMOVED_SHEET]
        else:
            if before["bath_action"] != after["bath_action"]:
                reasons.append(PORTION_CHANGED)
            if before["review"] != after["review"]:
                reasons.append(INSPECTION_CHANGED)
            if before["prepared_strip_ml"] != after["prepared_strip_ml"]:
                reasons.append(PREPARED_CHANGED)
            disposition = REVISED if reasons else CARRY_FORWARD
        for reason in reasons:
            by_reason[reason] = by_reason.get(reason, 0) + 1
        value = measured.get(identifier)
        if value is not None:
            evidence = {"kind": "observed_return", "return_id": identifier,
                        "return_ids": [identifier], "measured_strip_ml": value}
        else:
            evidence = {"kind": "released_sheet_and_returns", "return_ids": merge_info["return_ids"]}
        rows.append({
            "id": identifier,
            "disposition": disposition,
            "reasons": reasons,
            "base": before,
            "candidate": after,
            "delta": _delta(before, after),
            "measured_strip_ml": value,
            "evidence": evidence,
            "statement": _statement(identifier, disposition, reasons, before, after, value),
        })
    totals = {
        "screens": len(rows),
        "carry_forward": sum(row["disposition"] == CARRY_FORWARD for row in rows),
        "revised": sum(row["disposition"] == REVISED for row in rows),
        "measured": sum(row["measured_strip_ml"] is not None for row in rows),
        "by_reason": by_reason,
        "single_portion_limit_ml": BATH_SINGLE_PORTION_ML,
    }
    return rows, totals
