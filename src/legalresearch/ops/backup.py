"""Online backups made with SQLite's own backup API, plus verification and guarded restore.

A backup is a directory, not a bare file::

    data/backups/lexresearch-backup-20261212T101500Z-manual/
        database.sqlite3      written by sqlite3.Connection.backup()
        manifest.json         checksums, table counts, redacted configuration
        config.redacted.json  every credential masked; the environment is not copied
        uploads/              optional, only files under the configured upload directory

The directory is built under a ``.tmp-`` sibling and renamed only after the database passes
``PRAGMA integrity_check`` and the manifest has been written. A failure removes only that
temporary directory; an earlier backup is never touched. Restore verifies the manifest checksum
first, takes a pre-restore safety backup, and puts the database back through the same API.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from legalresearch import __version__
from legalresearch.config import Settings, get_settings

FORMAT = "lexresearch.backup/1"
DIR_PREFIX = "lexresearch-backup-"
_LABEL = re.compile(r"[^a-z0-9-]+")


class BackupError(RuntimeError):
    """A backup was not made, or a backup on disk is not what its manifest says."""


def _stamp(now: datetime | None = None) -> str:
    return (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")


def _slug(label: str) -> str:
    clean = _LABEL.sub("-", (label or "manual").strip().lower()).strip("-")
    return (clean or "manual")[:40]


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _connect_readonly(path: Path) -> sqlite3.Connection:
    uri = f"file:{path.as_posix()}?mode=ro"
    return sqlite3.connect(uri, uri=True, timeout=20)


def _integrity(path: Path) -> dict[str, Any]:
    """Quick and full integrity checks plus a foreign-key scan, read-only."""
    with closing(_connect_readonly(path)) as conn:
        quick = str(conn.execute("PRAGMA quick_check").fetchone()[0])
        full = str(conn.execute("PRAGMA integrity_check").fetchone()[0])
        violations = len(conn.execute("PRAGMA foreign_key_check").fetchall())
    return {"quick_check": quick, "integrity_check": full,
            "foreign_key_violations": violations,
            "ok": quick == "ok" and full == "ok" and violations == 0}


def _table_counts(path: Path) -> dict[str, int]:
    counts: dict[str, int] = {}
    with closing(_connect_readonly(path)) as conn:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "AND name NOT LIKE '%_fts%' ORDER BY name")]
        for name in names:
            try:
                counts[name] = int(conn.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0])  # nosec B608 - name is read from sqlite_master and quoted
            except sqlite3.Error:
                counts[name] = -1
    return counts


def _free_bytes(path: Path) -> int:
    probe = path
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    return int(shutil.disk_usage(probe).free)


def _unique_name(directory: Path, stamp: str, label: str) -> str:
    base = f"{DIR_PREFIX}{stamp}-{label}"
    candidate, suffix = base, 1
    while (directory / candidate).exists():
        suffix += 1
        candidate = f"{base}-{suffix}"
    return candidate


def _write_redacted_config(settings: Settings, target: Path) -> None:
    payload = {
        "note": ("a backup of the configuration the app was using, with every credential-shaped "
                 "value masked; the environment itself and .env are not copied"),
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "settings": settings.public_dict(),
    }
    target.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")


def _copy_uploads(source: Path, target: Path) -> dict[str, Any]:
    """Copy files under ``upload_dir`` without following a path out of it."""
    entries: dict[str, str] = {}
    total = 0
    source = source.resolve()
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        resolved = path.resolve()
        if source not in resolved.parents and resolved != source:
            continue  # a symlink pointing elsewhere is not part of this corpus
        relative = resolved.relative_to(source).as_posix()
        destination = target / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(resolved, destination)
        entries[relative] = _sha256(destination)
        total += destination.stat().st_size
    return {"included": True, "files": len(entries), "bytes": total, "checksums": entries}


def create_backup(settings: Settings | None = None, *, label: str = "manual",
                  include_uploads: bool | None = None) -> dict[str, Any]:
    """Write one verified backup; never overwrite an existing one.

    Raises :class:`BackupError` when the database is missing, the free space is insufficient, or
    the copy fails its integrity check. In every failure path only the new temporary directory is
    removed — nothing that already existed is deleted or replaced.
    """
    settings = settings or get_settings()
    settings.ensure_dirs()
    database = Path(settings.database_path)
    if not database.is_file():
        raise BackupError(f"no database at {database}; run `legalresearch init` first")
    from legalresearch.source_access.lifecycle import backup_copy_refusal
    refusal = backup_copy_refusal(database)
    if refusal:
        raise BackupError(refusal)
    label = _slug(label)
    include = settings.backup_include_uploads if include_uploads is None else bool(include_uploads)
    directory = Path(settings.backup_dir)
    directory.mkdir(parents=True, exist_ok=True)

    required = database.stat().st_size * 2 + 64 * 1024 * 1024
    if _free_bytes(directory) < required:
        raise BackupError("not enough free disk space for a database copy plus a safety margin")
    name = _unique_name(directory, _stamp(), label)
    staging = directory / f".tmp-{name}"
    staging.mkdir()
    db_copy = staging / "database.sqlite3"
    try:
        source = _connect_readonly(database)
        target = sqlite3.connect(db_copy)
        try:
            source.backup(target)
            target.execute("PRAGMA journal_mode=DELETE")
        finally:
            target.close()
            source.close()
        integrity = _integrity(db_copy)
        if not integrity["ok"]:
            raise BackupError(f"the copy failed integrity verification: {integrity}")
        _write_redacted_config(settings, staging / "config.redacted.json")
        uploads = {"included": False, "files": 0, "bytes": 0, "checksums": {}}
        if include and Path(settings.upload_dir).is_dir():
            uploads = _copy_uploads(Path(settings.upload_dir), staging / "uploads")
        database_hash = _sha256(db_copy)
        manifest = {
            "format": FORMAT,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "label": label,
            "app_version": __version__,
            "sqlite_version": sqlite3.sqlite_version,
            "database": {"file": "database.sqlite3", "bytes": db_copy.stat().st_size,
                         "sha256": database_hash},
            "integrity": integrity,
            "tables": _table_counts(db_copy),
            "uploads": uploads,
            "config": "config.redacted.json",
            "restore": ("legalresearch ops backup restore <name> --confirm RESTORE; a safety "
                        "backup is taken first and existing upload files are never overwritten"),
            "redaction": ("credentials are masked in the manifest and the configuration snapshot; "
                          ".env is never copied"),
        }
        manifest_path = staging / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2, default=str), encoding="utf-8")
        manifest_path_hash = _sha256(manifest_path)
        (staging / "manifest.sha256").write_text(manifest_path_hash + "\n", encoding="utf-8")
        final = directory / name
        os.replace(staging, final)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise

    manifest["manifest_sha256"] = manifest_path_hash
    manifest["path"] = str(final)
    manifest["name"] = name
    pruned = prune_backups(settings, keep=int(settings.backup_retention))
    return {"status": "created", "backup": manifest, "pruned": pruned,
            "note": ("a failed backup removes only its own temporary directory; an existing "
                     "backup was not replaced")}


def _read_manifest(path: Path) -> dict[str, Any]:
    try:
        data = json.loads((path / "manifest.json").read_text(encoding="utf-8"))
    except Exception as exc:
        raise BackupError(f"{path.name}: unreadable manifest ({type(exc).__name__}: {exc})") from exc
    if data.get("format") != FORMAT:
        raise BackupError(f"{path.name}: format {data.get('format')!r} is not {FORMAT}")
    return data


def list_backups(settings: Settings | None = None) -> list[dict[str, Any]]:
    """Newest first. A directory that is not ours, or has no readable manifest, is reported as
    invalid rather than silently counted as a usable backup."""
    settings = settings or get_settings()
    directory = Path(settings.backup_dir)
    if not directory.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    for entry in directory.iterdir():
        if not entry.is_dir() or not entry.name.startswith(DIR_PREFIX):
            continue
        try:
            manifest = _read_manifest(entry)
            rows.append({**manifest, "name": entry.name, "path": str(entry),
                         "present": True, "error": ""})
        except BackupError as exc:
            rows.append({"name": entry.name, "path": str(entry), "present": True,
                         "format": "unreadable", "error": str(exc)})
    return sorted(rows, key=lambda r: str(r.get("created_at") or ""), reverse=True)


def resolve_backup(name: str, settings: Settings | None = None) -> Path:
    """Resolve a backup *name* inside the backup directory. A path outside it is refused."""
    settings = settings or get_settings()
    directory = Path(settings.backup_dir).resolve()
    candidate = (directory / str(name)).resolve()
    if directory not in candidate.parents:
        raise BackupError("the backup must be a direct child of the configured backup directory")
    if not candidate.is_dir():
        raise BackupError(f"no backup named {name!r} in {directory}")
    if not candidate.name.startswith(DIR_PREFIX):
        raise BackupError("that directory was not created by this platform")
    return candidate


def verify_backup(path_or_name: str | Path, settings: Settings | None = None) -> dict[str, Any]:
    """Checksum and integrity check without changing anything."""
    settings = settings or get_settings()
    path = Path(path_or_name)
    if not path.is_absolute():
        path = resolve_backup(str(path_or_name), settings)
    manifest = _read_manifest(path)
    db_file = path / str(manifest.get("database", {}).get("file") or "database.sqlite3")
    problems: list[str] = []
    if not db_file.is_file():
        problems.append("database.sqlite3 is missing")
        result = {"ok": False, "problems": problems}
    else:
        expected = str(manifest.get("database", {}).get("sha256") or "")
        actual = _sha256(db_file)
        if expected and actual != expected:
            problems.append("the database checksum does not match the manifest")
        integrity = _integrity(db_file)
        if not integrity["ok"]:
            problems.append(f"integrity: {integrity}")
        uploads = manifest.get("uploads") or {}
        for relative, expected_hash in (uploads.get("checksums") or {}).items():
            upload = path / "uploads" / relative
            if not upload.is_file():
                problems.append(f"upload missing: {relative}")
            elif _sha256(upload) != expected_hash:
                problems.append(f"upload checksum mismatch: {relative}")
        result = {"ok": not problems, "problems": problems,
                  "sha256": actual, "checksum_matches": not expected or actual == expected,
                  "integrity": integrity,
                  "database_bytes": db_file.stat().st_size,
                  "tables": _table_counts(db_file)}
    manifest_expected = ""
    sidecar = path / "manifest.sha256"
    if sidecar.is_file():
        manifest_expected = sidecar.read_text(encoding="utf-8").strip()
    if manifest_expected:
        result["manifest_self_check"] = (_sha256(path / "manifest.json") == manifest_expected)
        if not result["manifest_self_check"]:
            result["ok"] = False
            problems.append("manifest.json does not match its recorded checksum")
    result.update({"name": path.name, "path": str(path),
                   "created_at": manifest.get("created_at"), "label": manifest.get("label"),
                   "format": manifest.get("format")})
    return result


def prune_backups(settings: Settings | None = None, *, keep: int = 10) -> list[str]:
    """Delete whole backup directories older than the newest ``keep``.

    Only directories whose name starts with :data:`DIR_PREFIX` and whose manifest reads are
    considered. ``keep <= 0`` disables pruning. The newest backup can never be removed.
    """
    settings = settings or get_settings()
    if keep <= 0:
        return []
    directory = Path(settings.backup_dir)
    if not directory.is_dir():
        return []
    valid = []
    for entry in directory.iterdir():
        if not entry.is_dir() or not entry.name.startswith(DIR_PREFIX):
            continue
        try:
            manifest = _read_manifest(entry)
            valid.append((str(manifest.get("created_at") or ""), entry))
        except BackupError:
            continue
    valid.sort(key=lambda item: item[0], reverse=True)
    removed: list[str] = []
    for _, entry in valid[max(1, int(keep)):]:
        shutil.rmtree(entry, ignore_errors=True)
        removed.append(entry.name)
    return removed


def restore_backup(name: str, settings: Settings | None = None, *, confirm: str = "",
                   restore_uploads: bool = False) -> dict[str, Any]:
    """Replace the live database with a verified backup. Requires ``confirm="RESTORE"``.

    A pre-restore backup is created first and its name is returned. Existing upload files are never
    overwritten: with ``restore_uploads=True`` only files absent from the current upload directory
    are copied. The running API must be restarted afterwards; connections this process owns are
    disposed before and after the swap.
    """
    settings = settings or get_settings()
    if str(confirm).strip().upper() != "RESTORE":
        raise PermissionError('restore needs the literal confirmation string "RESTORE"')
    if bool(getattr(settings, "api_require_key", False)) is False:
        pass  # local-only by default; the confirmation and human actor are the gate
    path = resolve_backup(name, settings)
    verified = verify_backup(path, settings)
    if not verified.get("ok"):
        raise BackupError(f"refusing to restore an unverified backup: {verified.get('problems')}")

    from legalresearch.db.base import get_engine

    safety = create_backup(settings, label="pre-restore", include_uploads=False)
    engine = get_engine()
    try:
        engine.dispose()
    except Exception:
        pass
    source = _connect_readonly(path / "database.sqlite3")
    target = sqlite3.connect(settings.database_path)
    try:
        # Old WAL frames would otherwise be replayed over the restored pages.
        target.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        source.backup(target)
        target.execute("PRAGMA journal_mode=WAL")
    finally:
        target.close()
        source.close()
    integrity = _integrity(Path(settings.database_path))
    if not integrity["ok"]:
        raise BackupError(
            "the restored database failed its integrity check; the pre-restore backup is "
            f"{safety['backup']['name']} — restore it before continuing")
    try:
        engine.dispose()
    except Exception:
        pass

    uploads_report = {"restored": 0, "skipped_existing": 0, "bytes": 0}
    if restore_uploads:
        bundle = path / "uploads"
        destination = Path(settings.upload_dir)
        destination.mkdir(parents=True, exist_ok=True)
        for file in sorted(bundle.rglob("*")) if bundle.is_dir() else []:
            if not file.is_file():
                continue
            relative = file.relative_to(bundle)
            target_file = destination / relative
            if target_file.exists():
                uploads_report["skipped_existing"] += 1
                continue
            target_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(file, target_file)
            uploads_report["restored"] += 1
            uploads_report["bytes"] += target_file.stat().st_size

    return {
        "status": "restored",
        "from": path.name,
        "database": str(settings.database_path),
        "integrity": integrity,
        "safety_backup": safety["backup"]["name"],
        "uploads": uploads_report,
        "restart_required": True,
        "note": ("the database file now contains the backup's contents through SQLite's backup "
                 "API; restart the application before relying on cached sessions"),
    }


def last_backup(settings: Settings | None = None) -> dict[str, Any] | None:
    rows = list_backups(settings)
    return rows[0] if rows else None


def backup_status(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    rows = list_backups(settings)
    latest = rows[0] if rows else None
    age_hours = None
    if latest and latest.get("created_at"):
        try:
            created = datetime.fromisoformat(str(latest["created_at"]))
            age_hours = round(
                (datetime.now(timezone.utc) - created.astimezone(timezone.utc)).total_seconds()
                / 3600.0, 1)
        except Exception:
            age_hours = None
    return {
        "backup_dir": str(settings.backup_dir),
        "retention": int(settings.backup_retention),
        "count": len(rows),
        "latest": latest,
        "age_hours": age_hours,
        "healthy": bool(latest) and latest.get("format") == FORMAT,
        "backups": rows[:20],
        "how": ("SQLite online backup API; each bundle carries a manifest with a SHA-256 of the "
                "database, table counts and a redacted configuration snapshot"),
    }
