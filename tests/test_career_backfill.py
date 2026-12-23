"""A final reviewed import cannot leave preliminary candidate facts selected."""
from pathlib import Path
import runpy
from uuid import uuid4

from sqlalchemy import text

from test_career_summaries import db, parsed, player_with_partial_career
from data_pipeline.ingestion.career_summaries import save_snapshots, save_sync_identity, snapshot_rows


def test_final_review_withdraws_only_unverified_owners_and_formats(db):
    reconcile = runpy.run_path(str(Path(__file__).parents[1] / "scripts/backfill_player_careers.py"))["reconcile_held_sources"]
    valid = player_with_partial_career(db)
    held = str(uuid4())
    db.execute(text("INSERT INTO players(id,canonical_name) VALUES (:id,'Held Candidate')"), {"id": held})
    for pid in (valid, held):
        save_snapshots(db, snapshot_rows(pid, parsed()))
        save_sync_identity(db, pid, parsed(), {"method": "reviewed"})
    withdrawn = reconcile(db, {valid}, {(valid, "Test"), (valid, "ODI")})
    assert withdrawn == [held]
    assert set(db.execute(text("SELECT player_id,format FROM player_career_records")).all()) == {(valid, "Test"), (valid, "ODI")}
    assert db.execute(text("SELECT player_id FROM career_sync_players")).scalar() == valid
    assert db.execute(text("SELECT runs FROM player_batting_stats WHERE player_id=:id"), {"id": valid}).scalar() == 5000
