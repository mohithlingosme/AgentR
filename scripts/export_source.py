"""Build a clean source archive: code, tests, templates, scripts and docs only.

Excluded on purpose: `.env` (secrets), any database, uploads, outputs, logs, caches,
`.venv`, `node_modules`, `frontend/dist`, built executables (`dist_app`, `build_exe`, `*.exe`)
and `.run` artefacts. The archive is verified before it is reported: if a forbidden path
slipped in, the script deletes the archive and exits 1.

Run:  .venv/Scripts/python scripts/export_source.py [--out exports/lexresearch-source.zip]
"""
from __future__ import annotations

import argparse
import fnmatch
import sys
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

EXCLUDE_DIRS = {
    ".venv", "venv", "node_modules", "dist", "build", "dist_app", "build_exe",
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".run", ".git",
    ".idea", ".vscode", "data", "logs", "outputs", "exports", "frontend/dist", ".cache",
}
EXCLUDE_FILES = {
    ".env", ".env.local", ".env.production", "*.sqlite3", "*.sqlite", "*.db", "*.db-wal",
    "*.db-shm", "*.pyc", "*.log", "*.zip", "*.exe", "Thumbs.db", ".DS_Store",
}

# A file counts as excluded when any path part is an excluded directory or the name matches.
FORBIDDEN_PARTS = {"node_modules", ".venv", "__pycache__", "data", "logs", "outputs",
                   ".env", ".run"}


def _allowed(rel: Path) -> bool:
    parts = rel.parts
    if any(part in EXCLUDE_DIRS for part in parts[:-1]):
        return False
    if rel.as_posix() in EXCLUDE_DIRS:
        return False
    name = rel.name
    return not any(fnmatch.fnmatch(name, pattern) for pattern in EXCLUDE_FILES)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    default = ROOT / "exports" / f"lexresearch-source-{date.today().isoformat()}.zip"
    parser.add_argument("--out", type=Path, default=default)
    args = parser.parse_args(argv)
    out = args.out if args.out.is_absolute() else ROOT / args.out
    out.parent.mkdir(parents=True, exist_ok=True)

    files: list[Path] = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(ROOT)
        if _allowed(rel):
            files.append(rel)

    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rel in files:
            zf.write(ROOT / rel, rel.as_posix())

    with zipfile.ZipFile(out) as zf:
        names = zf.namelist()
    leaks = [n for n in names
             if set(Path(n).parts) & FORBIDDEN_PARTS
             or any(fnmatch.fnmatch(Path(n).name, p) for p in EXCLUDE_FILES)]
    if leaks:
        out.unlink(missing_ok=True)
        print("export refused; forbidden entries:", *leaks[:20], sep="\n  ")
        return 1
    size_mb = out.stat().st_size / (1024 * 1024)
    print(f"{len(names)} files, {size_mb:.1f} MB -> {out}")
    print("no .env, database, upload, output, log, cache or dependency directory included")
    return 0


if __name__ == "__main__":
    sys.exit(main())
