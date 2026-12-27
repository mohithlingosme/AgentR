"""Rehearse ``legalresearch migrate`` against a *copy* of the live workspace database.

The live ``data/legalresearch.sqlite3`` is never opened for writing and never migrated; the charter
forbids it and so does this script. Instead the file is copied into a throwaway directory, the
pending additive steps are applied to the copy, and the before/after row counts prove that nothing
in the operator's data is dropped, renamed or truncated. The output is the evidence for the
database and backup/restore goals: it tells the operator what ``migrate`` would do on their real
workspace before they choose to run it.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

TABLE_SQL = "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"


def snapshot(db: Path) -> dict[str, int]:
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        out: dict[str, int] = {}
        for (name,) in con.execute(TABLE_SQL):
            try:
                out[name] = con.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
            except sqlite3.Error:
                out[name] = -1
        return out
    finally:
        con.close()


def main() -> int:
    from legalresearch.config import get_settings
    from legalresearch.db import migrations

    live = get_settings().database_path
    if not live.exists():
        print(f"no live database at {live}; nothing to rehearse")
        return 2

    work = Path(tempfile.mkdtemp(prefix="lrai-migrate-rehearsal-"))
    copy = work / live.name
    shutil.copy2(live, copy)
    print(f"live   : {live}\ncopy   : {copy}  ({copy.stat().st_size} bytes)")

    from sqlalchemy import create_engine

    # Every read and write below is aimed at the copy through an explicit engine, so no code path
    # can reach the live file even by way of the process-wide engine cache.
    eng = create_engine(f"sqlite:///{copy.as_posix()}")
    before = snapshot(copy)
    plan_a = migrations.plan(eng)
    print("\nBEFORE  version %s -> head %s, %d pending, %d tables, %d rows"
          % (plan_a["current_version"], plan_a["head_version"], len(plan_a["pending"]),
             len(before), sum(before.values())))
    print("  missing tables:", len(plan_a["drift"]["missing_tables"]))
    print("  pending steps :", [f'{s["version"]}:{s["name"]}' for s in plan_a["pending"]])

    result = migrations.migrate(eng, apply=True)

    after = snapshot(copy)
    plan_b = migrations.plan(eng)
    print("\nAFTER   version %s -> head %s, %d pending, %d tables, %d rows"
          % (plan_b["current_version"], plan_b["head_version"], len(plan_b["pending"]),
             len(after), sum(after.values())))
    print("  missing tables:", len(plan_b["drift"]["missing_tables"]))
    print("  ledger rows   :", len(plan_b["applied"]))

    gained = sorted(set(after) - set(before))
    lost = sorted(set(before) - set(after))
    changed = {t: (before[t], after[t]) for t in before if t in after and before[t] != after[t]}
    print("\nDATA PRESERVATION")
    print("  tables added  :", len(gained), gained[:8], "..." if len(gained) > 8 else "")
    print("  tables lost   :", len(lost), lost)
    print("  row-count moves:", changed)
    print("  apply result   :", json.dumps(result, default=str)[:300])

    out = {
        "live_path": str(live), "copy_path": str(copy),
        "before": {
            "current_version": plan_a["current_version"], "head_version": plan_a["head_version"],
            "pending": [s["version"] for s in plan_a["pending"]],
            "tables": len(before), "rows": sum(before.values()),
            "missing_tables": plan_a["drift"]["missing_tables"]},
        "after": {"current_version": plan_b["current_version"], "head_version": plan_b["head_version"],
                  "pending": [s["version"] for s in plan_b["pending"]],
                  "tables": len(after), "rows": sum(after.values()),
                  "missing_tables": plan_b["drift"]["missing_tables"]},
        "tables_added": gained, "tables_lost": lost, "row_count_changes": changed,
        "apply": result if isinstance(result, dict) else {"note": str(result)},
        "live_untouched": snapshot(live) == before,
    }
    dest = ROOT / "docs" / "charter" / "live-migrate-rehearsal.json"
    dest.write_text(json.dumps(out, indent=1, default=str), encoding="utf-8")
    print("\nlive file unchanged during rehearsal:", out["live_untouched"])
    print("->", dest)
    shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
