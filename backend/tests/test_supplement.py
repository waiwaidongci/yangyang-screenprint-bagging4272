import pytest

from src.domain.supplement import (
    CARRY_FORWARD,
    REVISED,
    merge_rows,
    reconcile,
)


def base_rows():
    return [
        {"id": "pending-a", "mesh_area_cm2": 800.0, "residue_pct": 40.0, "dry_minutes": 30.0,
         "strip_ml": 0.0, "observed": 0},
        {"id": "pending-b", "mesh_area_cm2": 1200.0, "residue_pct": 10.0, "dry_minutes": 60.0,
         "strip_ml": 0.0, "observed": 0},
        {"id": "done-a", "mesh_area_cm2": 900.0, "residue_pct": 20.0, "dry_minutes": 45.0,
         "strip_ml": 140.0, "observed": 1},
    ]


def record(identifier, action="combine_standard_batch", review=False, predicted=100.0,
           p90=110.0, prepared=110):
    return {"id": identifier, "predicted_strip_ml": predicted, "p90_strip_ml": p90,
            "bath_action": action, "prepared_strip_ml": prepared, "review": review}


def report(records):
    return {"artifact": {"records": records}}


def receipt(identifier, strip_ml=150.0):
    return {"id": identifier, "mesh_area_cm2": 1000.0, "residue_pct": 30.0,
            "dry_minutes": 40.0, "strip_ml": strip_ml, "observed": 1}


def test_merge_replaces_only_pending_and_keeps_observed_memory():
    merged, info = merge_rows(base_rows(), [receipt("pending-a", 160.0)])
    by_id = {row["id"]: row for row in merged}
    assert by_id["pending-a"]["strip_ml"] == 160.0 and by_id["pending-a"]["observed"] == 1
    assert by_id["pending-b"]["observed"] == 0
    assert by_id["done-a"]["strip_ml"] == 140.0
    assert info["replaced_ids"] == ["pending-a"]
    assert info["added_ids"] == []


def test_merge_adds_unknown_sheet_as_new_observation():
    merged, info = merge_rows(base_rows(), [receipt("new-sheet")])
    assert info["added_ids"] == ["new-sheet"]
    assert len(merged) == 4


def test_merge_refuses_to_overwrite_observed_sample():
    with pytest.raises(ValueError):
        merge_rows(base_rows(), [receipt("done-a")])


def test_merge_refuses_unobserved_receipt():
    with pytest.raises(ValueError):
        merge_rows(base_rows(), [{"id": "pending-a", "mesh_area_cm2": 1000.0,
                                  "residue_pct": 30.0, "dry_minutes": 40.0,
                                  "strip_ml": 0.0, "observed": 0}])


def test_merge_refuses_duplicate_receipts():
    with pytest.raises(ValueError):
        merge_rows(base_rows(), [receipt("pending-a"), receipt("pending-a")])


def test_reconcile_carries_forward_unchanged_sheet():
    before = report([record("pending-a"), record("done-a")])
    after = report([record("pending-a"), record("done-a")])
    rows, totals = reconcile(before, after, {"return_ids": [], "added_ids": [], "replaced_ids": []}, [])
    assert [row["disposition"] for row in rows] == [CARRY_FORWARD, CARRY_FORWARD]
    assert totals["carry_forward"] == 2 and totals["revised"] == 0
    assert all("沿用旧单" in row["statement"] for row in rows)


def test_reconcile_revises_on_action_change_and_names_it():
    before = report([record("pending-a")])
    after = report([record("pending-a", action="portion_separately", prepared=260, p90=250)])
    rows, totals = reconcile(before, after, {"return_ids": [], "added_ids": [], "replaced_ids": []}, [])
    assert rows[0]["disposition"] == REVISED
    assert "portion_changed" in rows[0]["reasons"]
    assert "分槽方式" in rows[0]["statement"]
    assert totals["by_reason"]["portion_changed"] == 1


def test_reconcile_marks_measured_sheet_as_replaced():
    before = report([record("pending-a"), record("pending-b")])
    after = report([record("pending-b")])
    rows, totals = reconcile(
        before, after, {"return_ids": ["pending-a"], "added_ids": [], "replaced_ids": ["pending-a"]},
        [receipt("pending-a", 160.0)],
    )
    replaced = next(row for row in rows if row["id"] == "pending-a")
    assert replaced["disposition"] == REVISED
    assert replaced["reasons"] == ["new_observation"]
    assert replaced["measured_strip_ml"] == 160.0
    assert "实测 160.0ml" in replaced["statement"]
    assert totals["measured"] == 1
    assert totals["carry_forward"] == 1


def test_reconcile_covers_every_sheet_in_the_union():
    before = report([record("pending-a"), record("pending-b")])
    after = report([record("pending-b"), record("pending-c")])
    rows, _ = reconcile(before, after, {"return_ids": [], "added_ids": [], "replaced_ids": []}, [])
    assert {row["id"] for row in rows} == {"pending-a", "pending-b", "pending-c"}
    added = next(row for row in rows if row["id"] == "pending-c")
    assert added["reasons"] == ["added_sheet"]
