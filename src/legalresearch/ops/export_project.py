"""Project-level export and import with a versioned manifest and per-file checksums.

The bundle is a directory::

    <project-code>-project-<stamp>/
        project.json        every project-scoped table, row for row
        sources.csv ...     human-readable views of the tables a reviewer opens first
        manuscript-vN.md    the latest manuscript body, if one exists
        README.md           what this is, what it preserves, how to import it
        manifest.json       format version, counts, SHA-256 of every file
        manifest.sha256     checksum of manifest.json
        uploads/            optional; only when explicitly requested

Import creates a **new** project by default, remaps every foreign key, preserves codes within that
project, approval records and audit history, and resets ``paid_api_approved``. A paid-API approval
is a decision this workstation made about one project; it must not travel with a file. The single
exception is ``flow_runs.code``, which is unique across the whole database rather than within a
project, so an imported run is given a fresh code and keeps everything else.
"""
from __future__ import annotations

import csv
import json
import os
import shutil
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import Date, DateTime, select, text
from sqlalchemy.orm import Session

from legalresearch import __version__
from legalresearch.config import Settings, get_settings
from legalresearch.db import models
from legalresearch.db.base import Base
from legalresearch.ops.backup import _sha256
from legalresearch.services import versions as instruction_versions

FORMAT = "lexresearch.project/1"
DIR_SUFFIX = "-project-export"
EXCLUDED_TABLES = {"users", "schema_migrations"}


def _reproducibility(settings: Settings) -> dict[str, Any]:
    """What produced the text inside this bundle, as far as a bundle can say.

    The manifest already answers "which rows and which checksums". This block answers the next
    question a reader asks: which prompt library, scoring rubric and screening rules were installed
    when the model-derived sentences were written, and which backend was configured here. The
    digests are of the code that ran (see ``services/versions.py``). They are not a claim that a
    reviewer can regenerate the text: the prompt *inputs* are the project rows, the operator's
    research profile and the provider responses at the time, none of which a portable bundle
    reproduces, and no model output is stored with its full prompt.
    """
    return {
        "exporter_version": __version__,
        "instructions": instruction_versions.snapshot(),
        "model_backend": settings.llm_backend,
        "model_name": (settings.ollama_model if settings.llm_backend == "ollama"
                       else settings.openai_compatible_model),
        "provider_keys_included": False,
        "caveat": ("digests identify the shipped instructions, not the inputs: a bundle cannot "
                   "regenerate model text, and every model-derived row still carries its own "
                   "per-record provenance fields"),
    }

#: CSVs a person is most likely to open; everything else stays in project.json.
CSV_COLUMNS: dict[str, tuple[str, ...]] = {
    "research_sources": ("code", "title", "source_kind", "provider", "publication_year",
                         "doi", "url", "screening_state", "is_sample_data"),
    "extracted_claims": ("code", "claim_text", "claim_type", "verification_status",
                         "reviewer_status", "provenance", "is_sample_data"),
    "claim_evidence": ("claim_id", "source_id", "relation", "pinpoint", "quote_text",
                       "quote_provenance", "verification_status"),
    "approval_records": ("id", "gate", "state", "decided_by_name", "decided_at",
                         "decision_note", "created_at"),
    "cost_ledger": ("entry_code", "occurred_at", "item", "provider", "direction",
                    "amount_inr", "approved_by"),
    "manuscript_versions": ("id", "version", "label", "kind", "title", "word_count", "status",
                            "approval_state", "approved_by", "generated_by", "model_used"),
}


class ImportError_(RuntimeError):
    """A bundle is malformed, incomplete, or incompatible with this version."""


def _jsonable(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if isinstance(value, bytes):
        return value.hex()
    try:
        json.dumps(value)
        return value
    except TypeError:
        return str(value)


def _rows(session: Session, table, project_id: int,
          included_ids: dict[str, set[int]]) -> list[dict[str, Any]]:
    if table.name == "research_projects":
        stmt = select(table).where(table.c.id == project_id)
    elif "project_id" in table.c:
        stmt = select(table).where(table.c.project_id == project_id)
    else:
        fks = [fk for fk in table.foreign_keys if fk.column.table.name in included_ids]
        if not fks:
            return []
        stmt = select(table)
    rows = [dict(row._mapping) for row in session.execute(stmt).all()]
    if table.name == "research_projects" or "project_id" in table.c:
        return rows
    wanted_fks: list[tuple[str, str]] = []
    for fk in table.foreign_keys:
        target = fk.column.table.name
        if target not in included_ids:
            return []
        wanted_fks.append((fk.parent.name, target))
    kept = []
    for row in rows:
        if all(row.get(column) is not None and int(row[column]) in included_ids[target]
               for column, target in wanted_fks):
            kept.append(row)
    return kept


def _collect(session: Session, project_id: int) -> tuple[list[str], dict[str, list[dict]]]:
    order: list[str] = []
    data: dict[str, list[dict]] = {}
    included_ids: dict[str, set[int]] = {}
    for table in Base.metadata.sorted_tables:
        if table.name in EXCLUDED_TABLES:
            continue
        rows = _rows(session, table, project_id, included_ids)
        if not rows:
            continue
        clean = [{key: _jsonable(value) for key, value in row.items()} for row in rows]
        order.append(table.name)
        data[table.name] = clean
        if "id" in table.c:
            included_ids[table.name] = {int(row["id"]) for row in clean
                                        if row.get("id") is not None}
    return order, data


def _write_csv(path: Path, rows: list[dict], columns: tuple[str, ...]) -> int:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(columns)
        written = 0
        for row in rows:
            writer.writerow([row.get(column, "") for column in columns])
            written += 1
    return written


def export_project(session: Session, project: models.ResearchProject,
                   settings: Settings | None = None, *, include_uploads: bool = False,
                   label: str = "") -> dict[str, Any]:
    settings = settings or get_settings()
    settings.ensure_dirs()
    from legalresearch.source_access import lifecycle as rights_lifecycle
    rights_lifecycle.assert_project_documents_action(session, project.id, "export_document")
    if include_uploads:
        rights_lifecycle.assert_project_documents_action(session, project.id, "retain_copy")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    tag = "".join(ch for ch in (label or "").lower() if ch.isalnum() or ch == "-")[:24]
    base = f"{project.code.lower()}-project-{stamp}" + (f"-{tag}" if tag else "")
    directory = Path(settings.export_dir)
    directory.mkdir(parents=True, exist_ok=True)
    name = base
    suffix = 1
    while (directory / name).exists():
        suffix += 1
        name = f"{base}-{suffix}"
    staging = directory / f".tmp-{name}"
    staging.mkdir()
    try:
        order, data = _collect(session, project.id)
        reproducibility = _reproducibility(settings)
        payload = {
            "format": FORMAT,
            "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "exported_by_version": __version__,
            "source_project": {"id": project.id, "code": project.code, "title": project.title,
                               "exported_code": project.code},
            "reproducibility": reproducibility,
            "table_order": order,
            "tables": data,
            "excludes": ["users and credentials", ".env", "the database file itself",
                         "backups", "scheduled timer processes"],
        }
        (staging / "project.json").write_text(
            json.dumps(payload, indent=2, default=str), encoding="utf-8")
        for table_name, columns in CSV_COLUMNS.items():
            rows = data.get(table_name) or []
            if rows:
                _write_csv(staging / f"{table_name}.csv", rows, columns)
        versions = data.get("manuscript_versions") or []
        if versions:
            latest = max(versions, key=lambda r: int(r.get("version") or 0))
            body = str(latest.get("body_markdown") or "")
            header = (f"<!-- exported from {project.code} version {latest.get('version')}; "
                      f"approval_state={latest.get('approval_state')} "
                      f"status={latest.get('status')}; this file is a copy, not a new decision -->\n\n")
            (staging / f"manuscript-v{latest.get('version')}.md").write_text(
                header + body, encoding="utf-8")
        uploads = {"included": False, "files": 0, "bytes": 0}
        if include_uploads and Path(settings.upload_dir).is_dir():
            target = staging / "uploads"
            target.mkdir()
            source = Path(settings.upload_dir).resolve()
            count = total = 0
            for file in sorted(source.rglob("*")):
                if not file.is_file():
                    continue
                resolved = file.resolve()
                if source not in resolved.parents:
                    continue
                destination = target / resolved.relative_to(source)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(resolved, destination)
                count += 1
                total += destination.stat().st_size
            uploads = {"included": True, "files": count, "bytes": total}
        readme = _readme(project, name, uploads, reproducibility)
        (staging / "README.md").write_text(readme, encoding="utf-8")
        counts = {table: len(rows) for table, rows in data.items()}
        files = {}
        for path in sorted(staging.rglob("*")):
            if path.is_file() and path.name not in ("manifest.json", "manifest.sha256"):
                files[path.relative_to(staging).as_posix()] = _sha256(path)
        manifest = {
            "format": FORMAT,
            "format_version": 1,
            "import_supported_formats": [FORMAT],
            "exported_at": payload["exported_at"],
            "exported_by_version": __version__,
            "source_project": payload["source_project"],
            "reproducibility": {
                "instructions": reproducibility["instructions"]["prompt_library"]["version"],
                "digests": {k: v["version"] for k, v
                            in reproducibility["instructions"].items()
                            if isinstance(v, dict) and "version" in v},
                "declared": reproducibility["instructions"]["rubric"]["declared"],
                "model_backend": reproducibility["model_backend"],
                "model_name": reproducibility["model_name"],
                "provider_keys_included": False,
                "caveat": reproducibility["caveat"],
            },
            "counts": counts,
            "files": files,
            "uploads": uploads,
            "preserves": ["question and protocol text", "sources and their provenance",
                          "claims and evidence with verification states",
                          "legal authorities and provisions", "manuscript versions and sections",
                          "journals, publication packages and reviewer reports",
                          "approval records and audit history", "cost ledger entries"],
            "resets_on_import": ["project code (a new one is allocated)",
                                 "paid-API approval (must be granted again on this workstation)",
                                 "scheduled jobs are imported disabled"],
        }
        manifest_path = staging / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
        (staging / "manifest.sha256").write_text(_sha256(manifest_path) + "\n", encoding="utf-8")
        final = directory / name
        os.replace(staging, final)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return {"status": "exported", "path": str(final), "name": name,
            "bytes": sum(p.stat().st_size for p in final.rglob("*") if p.is_file()),
            "counts": {table: len(rows) for table, rows in data.items()},
            "files": len(files), "uploads": uploads,
            "note": ("the bundle is a copy for portability; it does not mark anything approved, "
                     "and importing it resets paid-API approval")}


def _readme(project, name: str, uploads: dict, reproducibility: dict | None = None) -> str:
    instructions = ((reproducibility or {}).get("instructions") or {})

    def digest(key: str) -> str:
        entry = instructions.get(key)
        return str(entry.get("version")) if isinstance(entry, dict) else "—"

    version_lines = "\n".join(
        f"| {label} | `{digest(key)}` |"
        for key, label in (("prompt_library", "prompt library"),
                           ("query_templates", "query templates"),
                           ("screening_rules", "screening and de-duplication rules"),
                           ("model_profiles", "model task profiles"),
                           ("rubric", "ROQE rubric and thresholds"),
                           ("gate_policy", "approval gate catalogue"),
                           ("providers", "provider set"))
    )
    return f"""# Project export — {project.code}

**Title:** {project.title}
**Exported:** {name}
**Format:** `{FORMAT}`

## What this bundle contains

`project.json` holds every project-scoped row: the brief, questions, protocol versions, topic
candidates, sources, legal authorities and provisions, claims and their evidence, gaps, manuscript
versions and sections, reviewer reports, journals, publication packages, approvals, audit history
and the cost ledger. Provenance fields and verification states are copied as recorded — nothing is
upgraded, and an AI-derived row stays labelled as such.

CSV files are convenience views of the tables a reviewer is most likely to open. The JSON file is
the authoritative copy; a CSV must not be re-imported.

Manuscript files are copies. They are not new approvals and do not change the version they came
from.

Uploaded source files are **{"included under uploads/" if uploads.get("included") else "not included"}**.

## What is not copied

Credentials, `.env`, the database file and backup directories are not part of an export. The
manifest records a SHA-256 for every file, so a bundle can be checked before it is trusted.

## What produced the text

| instruction set | revision in force at export |
| --- | --- |
{version_lines}

Model backend configured on this machine: `{(reproducibility or {}).get('model_backend', 'none')}`
model `{(reproducibility or {}).get('model_name', '') or '—'}`.

These are content digests of the code that was installed, so a reader can tell whether two exports
were produced by the same instructions. {(reproducibility or {}).get('caveat', '')}

## Import

    legalresearch ops project import <this-directory-name> --actor "Your Name" --confirm IMPORT

The import creates a **new** project with a fresh code. Paid-API approval is reset; approval and
audit history is preserved as history and cannot silently authorise spending on the new copy.
Scheduled jobs, if any were exported, arrive disabled.
"""


def verify_bundle(path: str | Path, settings: Settings | None = None) -> dict[str, Any]:
    path = Path(path)
    problems: list[str] = []
    manifest_path = path / "manifest.json"
    if not manifest_path.is_file():
        raise ImportError_(f"no manifest.json in {path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ImportError_(f"unreadable manifest: {type(exc).__name__}: {exc}") from exc
    if manifest.get("format") not in (FORMAT,):
        raise ImportError_(f"unsupported bundle format {manifest.get('format')!r}; "
                           f"this build imports {FORMAT}")
    sidecar = path / "manifest.sha256"
    if sidecar.is_file():
        expected = sidecar.read_text(encoding="utf-8").strip()
        if _sha256(manifest_path) != expected:
            problems.append("manifest.json does not match manifest.sha256")
    for relative, expected in (manifest.get("files") or {}).items():
        file = path / relative
        if not file.is_file():
            problems.append(f"missing file: {relative}")
            continue
        candidate = file.resolve()
        if path.resolve() not in candidate.parents:
            problems.append(f"file escapes the bundle: {relative}")
            continue
        if _sha256(file) != expected:
            problems.append(f"checksum mismatch: {relative}")
    project_json = path / "project.json"
    if not project_json.is_file():
        problems.append("project.json is missing")
    return {"ok": not problems, "problems": problems, "path": str(path),
            "format": manifest.get("format"), "source_project": manifest.get("source_project"),
            "counts": manifest.get("counts"), "files": len(manifest.get("files") or {}),
            "uploads": manifest.get("uploads"),
            "note": "verification only; nothing was imported"}


def resolve_bundle(name: str, settings: Settings | None = None) -> Path:
    settings = settings or get_settings()
    root = Path(settings.export_dir).resolve()
    candidate = (root / str(name)).resolve()
    if root not in candidate.parents:
        raise ImportError_("the bundle must be a direct child of the configured export directory")
    if not candidate.is_dir():
        raise ImportError_(f"no export bundle named {name!r} in {root}")
    return candidate


def _restore_value(column, value: Any) -> Any:
    if value is None:
        return None
    if isinstance(column.type, DateTime) and isinstance(value, str):
        text = value.replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return value
        return parsed.replace(tzinfo=None) if parsed.tzinfo else parsed
    if isinstance(column.type, Date) and isinstance(value, str) and not isinstance(
            column.type, DateTime):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return value
    return value


def _unique_code(session: Session, base: str) -> str:
    candidate = f"{base}-IMP"[:64]
    suffix = 1
    while session.scalar(select(models.ResearchProject.id)
                         .where(models.ResearchProject.code == candidate)):
        suffix += 1
        candidate = f"{base}-IMP{suffix}"[:64]
    return candidate


def _unique_flow_code(session: Session) -> str:
    """``flow_runs.code`` is unique across the whole database, not per project.

    Carrying the original code into a database that still holds the exported run aborts the import
    with an IntegrityError, so an imported project could never be restored into the same
    installation it came from. The code is an opaque handle, not researcher-visible meaning, so the
    copy is given a fresh one and every foreign key still resolves by remapped id.
    """
    while True:
        candidate = f"FLOW-{uuid.uuid4().hex[:10]}"
        if not session.scalar(select(models.FlowRun.id).where(models.FlowRun.code == candidate)):
            return candidate


def import_project(session: Session, bundle: str | Path, settings: Settings | None = None, *,
                   actor: str = "", confirm: str = "") -> dict[str, Any]:
    """Create a new project from a verified bundle. Requires ``confirm="IMPORT"``."""
    if str(confirm).strip().upper() != "IMPORT":
        raise PermissionError('importing a project needs the literal confirmation string "IMPORT"')
    settings = settings or get_settings()
    path = Path(bundle)
    verification = verify_bundle(path, settings)
    if not verification.get("ok"):
        raise ImportError_(f"the bundle failed verification: {verification['problems']}")
    payload = json.loads((path / "project.json").read_text(encoding="utf-8"))
    order = [str(name) for name in payload.get("table_order") or []]
    tables = payload.get("tables") or {}
    if "research_projects" not in tables:
        raise ImportError_("project.json has no research_projects row")
    meta_tables = {table.name: table for table in Base.metadata.sorted_tables}
    unknown = [name for name in order if name not in meta_tables]
    if unknown:
        raise ImportError_(f"bundle names tables this build does not know: {unknown}")
    project_row = dict(tables["research_projects"][0])
    old_project_id = int(project_row.pop("id"))
    new_code = _unique_code(session, str(project_row.get("code") or "PROJECT"))
    project_row["code"] = new_code
    project_row["title"] = (str(project_row.get("title") or "Imported project")
                            + f" (imported {date.today().isoformat()})")
    project_row["owner_id"] = None
    project_row["paid_api_approved"] = False
    project_row["thesis_approved_by"] = None
    overrides = dict(project_row.get("settings_overrides") or {})
    overrides["imported_from"] = {
        "bundle": path.name,
        "source_project_code": (payload.get("source_project") or {}).get("code"),
        "source_project_id": old_project_id,
        "imported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "format": FORMAT,
        "paid_api_approval_reset": True,
    }
    project_row["settings_overrides"] = overrides
    project_table = meta_tables["research_projects"]
    for column in project_table.c:
        if column.name in project_row:
            project_row[column.name] = _restore_value(column, project_row[column.name])
    # approval_records and research_tasks point at each other. Deferring the foreign-key check to
    # the end of this transaction lets both sides be inserted and then resolved by remapped id.
    session.execute(text("PRAGMA defer_foreign_keys=ON"))
    result = session.execute(project_table.insert().values(**project_row))
    new_project_id = int(result.inserted_primary_key[0])
    project_ids = {old_project_id: new_project_id}
    imported: dict[str, int] = {"research_projects": 1}
    deferred: list[tuple[str, int, str, str, int]] = []
    id_maps: dict[str, dict[int, int]] = {"research_projects": dict(project_ids)}

    for name in order:
        if name == "research_projects":
            continue
        table = meta_tables[name]
        rows = tables.get(name) or []
        if not rows:
            continue
        local_maps: dict[int, int] = {}
        imported[name] = 0
        foreign_keys = list(table.foreign_keys)
        for raw in rows:
            row = {key: value for key, value in raw.items() if key in table.c}
            row.pop("id", None)
            waiting: list[tuple[str, str, int]] = []
            for fk in foreign_keys:
                column = fk.parent.name
                target = fk.column.table.name
                value = row.get(column)
                if value is None:
                    continue
                if target == "research_projects":
                    row[column] = project_ids[int(value)]
                elif target in id_maps:
                    mapping = id_maps[target].get(int(value))
                    if mapping is None:
                        raise ImportError_(
                            f"{name}.{column} points at {target} row {value}, which the bundle "
                            "does not carry")
                    row[column] = mapping
                elif target in tables or target == table.name:
                    # A cycle, or a parent table ordered later. Insert with NULL and resolve after.
                    if not fk.parent.nullable:
                        raise ImportError_(
                            f"{name}.{column} is required and points at {target}, which the "
                            "bundle orders later; this bundle cannot be imported safely")
                    waiting.append((column, target, int(value)))
                    row[column] = None
                elif fk.parent.nullable:
                    row[column] = None
                else:
                    raise ImportError_(
                        f"{name}.{column} requires a {target} row that a bundle does not carry")
            for column in table.c:
                if column.name in row:
                    row[column.name] = _restore_value(column, row[column.name])
            if name == "scheduled_jobs":
                row["enabled"] = False
                row["next_run_at"] = None
                row["last_status"] = ""
                row["last_run_id"] = None
            if name == "flow_runs" and row.get("code"):
                row["code"] = _unique_flow_code(session)
            if name == "audit_logs":
                note = str(row.get("note") or "")
                row["note"] = (f"[imported] {note}" if note else
                               "[imported] audit history copied from a project export")[:4000]
            inserted = session.execute(table.insert().values(**row))
            new_id = (int(inserted.inserted_primary_key[0])
                      if "id" in table.c else None)
            if new_id is not None:
                local_maps[int(raw["id"])] = new_id
                for column, target, old_value in waiting:
                    deferred.append((name, new_id, column, target, old_value))
            imported[name] += 1
        id_maps[name] = dict(local_maps)

    for table_name, new_id, column, target, old_value in deferred:
        mapping = None
        if target == "research_projects":
            mapping = project_ids.get(old_value)
        elif target in id_maps:
            mapping = id_maps[target].get(old_value)
        if mapping is None:
            raise ImportError_(
                f"cannot resolve {table_name}.{column}: {target} row {old_value} is not in the "
                "bundle")
        table = meta_tables[table_name]
        pk = list(table.primary_key.columns)
        session.execute(table.update().where(pk[0] == new_id).values({column: mapping}))
    from legalresearch.services import projects as project_service

    project_service.audit(session, new_project_id, "ops.project_imported", "research_project",
                          new_code, after={"bundle": path.name, "tables": imported},
                          actor=actor or "operator", actor_kind="USER")
    session.flush()
    return {"status": "imported", "project_id": new_project_id, "code": new_code,
            "tables": imported, "bundle": path.name,
            "verification": {"format": verification.get("format"),
                             "files": verification.get("files")},
            "reset": {"paid_api_approved": False,
                      "scheduled_jobs": "disabled",
                      "note": ("approval and audit history was copied as history; it cannot "
                               "authorise spending on this new project")},
            "manifest_counts": verification.get("counts")}
