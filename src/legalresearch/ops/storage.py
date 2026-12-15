"""Storage visibility and the only two safe maintenance actions.

The platform never deletes a source document, a manuscript, an evidence row or a backup as part of
routine housekeeping. What it can measure is every directory it writes, and what it may remove is
limited to the HTTP cache (files that a request can fetch again) and old exports only when a human
names them. ``cleanup_caches`` is a dry run unless it is explicitly confirmed.
"""
from __future__ import annotations

import os
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from legalresearch.config import Settings, get_settings
from legalresearch.ops.backup import backup_status


class StorageError(RuntimeError):
    pass


def _tree(path: Path) -> tuple[int, int, int]:
    """(files, bytes, newest_mtime) under ``path`` without following symlinks out of it."""
    files = size = 0
    newest = 0.0
    if not path.exists():
        return 0, 0, 0
    for root, dirs, names in os.walk(path, followlinks=False):
        for name in names:
            try:
                info = os.stat(os.path.join(root, name), follow_symlinks=False)
            except OSError:
                continue
            files += 1
            size += int(info.st_size)
            newest = max(newest, float(info.st_mtime))
    return files, size, int(newest)


def _largest(path: Path, limit: int = 10) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.exists():
        return rows
    for root, dirs, names in os.walk(path, followlinks=False):
        for name in names:
            try:
                full = Path(root) / name
                info = full.stat(follow_symlinks=False)
            except OSError:
                continue
            rows.append({"path": str(full), "bytes": int(info.st_size),
                         "modified_at": datetime.fromtimestamp(
                             info.st_mtime, timezone.utc).isoformat(timespec="seconds")})
    return sorted(rows, key=lambda r: r["bytes"], reverse=True)[:limit]


def scan(settings: Settings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    database = Path(settings.database_path)
    directories = {
        "database": database.parent,
        "uploads": Path(settings.upload_dir),
        "documents": Path(settings.output_dir),
        "exports": Path(settings.export_dir),
        "cache": Path(settings.cache_dir),
        "backups": Path(settings.backup_dir),
        "logs": Path(settings.log_dir),
    }
    rows: dict[str, dict[str, Any]] = {}
    for name, path in directories.items():
        files, size, newest = _tree(path)
        rows[name] = {
            "path": str(path), "exists": path.exists(),
            "files": files, "bytes": size,
            "mb": round(size / 1_048_576.0, 2),
            "newest_at": (datetime.fromtimestamp(newest, timezone.utc).isoformat(timespec="seconds")
                          if newest else ""),
        }
    db_bytes = database.stat().st_size if database.is_file() else 0
    db_sidecars = sum((database.with_name(database.name + suffix)).stat().st_size
                      for suffix in ("-wal", "-shm")
                      if database.with_name(database.name + suffix).is_file())
    upload_extensions: dict[str, int] = {}
    upload_dir = Path(settings.upload_dir)
    if upload_dir.is_dir():
        for path in upload_dir.rglob("*"):
            if path.is_file():
                suffix = path.suffix.lower() or "(none)"
                upload_extensions[suffix] = upload_extensions.get(suffix, 0) + 1
    total = sum(row["bytes"] for row in rows.values()) + db_sidecars
    disk = shutil.disk_usage(database.parent if database.parent.exists() else Path.cwd())
    return {
        "status": "ok",
        "directories": rows,
        "database": {"path": str(database), "bytes": db_bytes,
                     "mb": round(db_bytes / 1_048_576.0, 2),
                     "wal_bytes": db_sidecars},
        "uploads_by_extension": dict(sorted(upload_extensions.items())),
        "total_bytes": total,
        "total_mb": round(total / 1_048_576.0, 2),
        "disk": {"free_bytes": int(disk.free), "free_gb": round(disk.free / 1_073_741_824.0, 2),
                 "total_gb": round(disk.total / 1_073_741_824.0, 2)},
        "largest_files": _largest(Path(settings.data_dir)),
        "backups": backup_status(settings),
        "never_removed_automatically": [
            "research_sources and their uploaded files", "claims and claim_evidence",
            "manuscript_versions and manuscript_sections", "approval_records and audit_logs",
            "backup directories", "exports a human has not named"],
        "note": ("sizes are measured from the filesystem; they may briefly differ from database "
                 "counts while a WAL file is being checkpointed"),
    }


def _cache_files(settings: Settings) -> list[tuple[float, int, Path]]:
    root = Path(settings.cache_dir)
    if not root.is_dir():
        return []
    out: list[tuple[float, int, Path]] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        try:
            info = path.stat()
        except OSError:
            continue
        out.append((float(info.st_mtime), int(info.st_size), path))
    return out


def cleanup_caches(settings: Settings | None = None, *, dry_run: bool = True,
                   confirm: str = "", older_than_days: int | None = None,
                   max_mb: int | None = None) -> dict[str, Any]:
    """Remove reusable cache files only. ``dry_run`` defaults to true and is safe to call freely.

    A file is removed when it is older than ``cache_cleanup_days`` **or** when the cache exceeds
    ``http_cache_max_mb`` (oldest first). Critical rows are never consulted for deletion; this
    function only walks the configured cache directory.
    """
    settings = settings or get_settings()
    if not dry_run and str(confirm).strip().upper() != "CLEAN CACHE":
        raise PermissionError('cleanup needs the literal confirmation string "CLEAN CACHE"')
    days = int(older_than_days if older_than_days is not None else settings.cache_cleanup_days)
    cap = int(max_mb if max_mb is not None else settings.http_cache_max_mb)
    files = sorted(_cache_files(settings))
    cutoff = datetime.now(timezone.utc) - timedelta(days=max(0, days))
    selected: list[tuple[float, int, Path]] = []
    if days > 0:
        for mtime, size, path in files:
            if datetime.fromtimestamp(mtime, timezone.utc) < cutoff:
                selected.append((mtime, size, path))
    selected_paths = {p for _, _, p in selected}
    kept = [(m, s, p) for m, s, p in files if p not in selected_paths]
    kept_total = sum(s for _, s, _ in kept)
    if cap > 0 and kept_total > cap * 1_048_576:
        for mtime, size, path in kept:  # oldest first
            if kept_total <= cap * 1_048_576:
                break
            selected.append((mtime, size, path))
            selected_paths.add(path)
            kept_total -= size
    freed = sum(size for _, size, _ in selected)
    errors: list[str] = []
    removed = 0
    if not dry_run:
        for _, _, path in selected:
            try:
                path.unlink()
                removed += 1
            except OSError as exc:
                errors.append(f"{path.name}: {exc}")
    return {
        "status": "would_clean" if dry_run else "cleaned",
        "dry_run": dry_run,
        "cache_dir": str(settings.cache_dir),
        "candidates": len(selected),
        "bytes": freed,
        "mb": round(freed / 1_048_576.0, 2),
        "removed": removed,
        "errors": errors[:20],
        "kept": len(files) - len(selected),
        "older_than_days": days,
        "cap_mb": cap,
        "untouched": ("the database, uploads, outputs, exports, backups, logs and every research "
                      "record are outside this operation"),
        "confirmation": '"CLEAN CACHE" is required when dry_run is false',
    }


def integrity_check(settings: Settings | None = None) -> dict[str, Any]:
    """SQLite integrity and foreign-key checks against the live database, read-only."""
    settings = settings or get_settings()
    from legalresearch.ops.backup import _integrity  # one implementation, one definition of ok

    database = Path(settings.database_path)
    if not database.is_file():
        raise StorageError(f"no database at {database}")
    result = _integrity(database)
    result.update({"database": str(database),
                   "bytes": database.stat().st_size,
                   "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "note": ("read-only; a failing check is reported, never repaired in place — "
                            "restore a verified backup or copy the file for an out-of-band check")})
    return result
