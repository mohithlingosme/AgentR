"""SQLite FTS5 mirrors for full-text search over sources, claims and document chunks.

The virtual tables are additive: if FTS5 is unavailable the platform still works and
falls back to LIKE queries, so nothing depends on this module succeeding.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

log = logging.getLogger(__name__)

FTS_TABLES = {
    "fts_sources": {
        "columns": ["title", "abstract", "venue", "authors_text", "notes"],
        "unindexed": ["source_id"],
    },
    "fts_claims": {
        "columns": ["claim_text", "statute_ref", "case_ref", "notes"],
        "unindexed": ["claim_id"],
    },
    "fts_chunks": {
        "columns": ["text"],
        "unindexed": ["chunk_id", "locator"],
    },
}


def _safe_match(query: str) -> str:
    """Turn user input into a safe FTS5 MATCH expression.

    Bare quotes/operators would raise a syntax error, so each token is quoted and
    prefix-matched.
    """
    tokens = re.findall(r"[\w\-]+", query or "")
    if not tokens:
        return ""
    return " AND ".join(f'"{tok}"*' for tok in tokens[:16])


def apply_fts(engine: Engine) -> bool:
    """Create FTS tables + sync triggers. Idempotent; returns True on success."""
    if engine.dialect.name != "sqlite":
        return False
    ddl = [
        """CREATE VIRTUAL TABLE IF NOT EXISTS fts_sources USING fts5(
               title, abstract, venue, authors_text, notes,
               source_id UNINDEXED, project_id UNINDEXED, content='')""",
        """CREATE VIRTUAL TABLE IF NOT EXISTS fts_claims USING fts5(
               claim_text, statute_ref, case_ref, notes,
               claim_id UNINDEXED, project_id UNINDEXED, content='')""",
        """CREATE VIRTUAL TABLE IF NOT EXISTS fts_chunks USING fts5(
               text, locator, chunk_id UNINDEXED, document_id UNINDEXED,
               project_id UNINDEXED, content='')""",
    ]
    try:
        with engine.begin() as conn:
            for stmt in ddl:
                conn.execute(text(stmt))
        return True
    except Exception as exc:  # pragma: no cover - build dependent
        log.warning("FTS5 setup failed: %s", exc)
        return False


def index_source(engine: Engine, source: Any) -> None:
    """(Re)index one research source row."""
    authors = "; ".join(
        a if isinstance(a, str) else str(a) for a in (source.authors or [])
    )
    existing = _row_id(engine, "fts_sources", "source_id", source.id)
    with engine.begin() as conn:
        if existing:
            conn.execute(text("DELETE FROM fts_sources WHERE rowid=:r"), {"r": existing})
        conn.execute(
            text(
                "INSERT INTO fts_sources(rowid, title, abstract, venue, authors_text, notes,"
                " source_id, project_id) VALUES (:r,:t,:a,:v,:au,:n,:sid,:pid)"
            ),
            {
                "r": _next_rowid(engine),
                "t": source.title or "",
                "a": source.abstract or "",
                "v": source.venue or "",
                "au": authors,
                "n": source.notes or "",
                "sid": source.id,
                "pid": source.project_id,
            },
        )


def index_claim(engine: Engine, claim: Any) -> None:
    with engine.begin() as conn:
        existing = _row_id(engine, "fts_claims", "claim_id", claim.id)
        if existing:
            conn.execute(text("DELETE FROM fts_claims WHERE rowid=:r"), {"r": existing})
        conn.execute(
            text(
                "INSERT INTO fts_claims(rowid, claim_text, statute_ref, case_ref, notes,"
                " claim_id, project_id) VALUES (:r,:c,:s,:cs,:n,:cid,:pid)"
            ),
            {
                "r": _next_rowid(engine),
                "c": claim.claim_text or "",
                "s": claim.statute_ref or "",
                "cs": claim.case_ref or "",
                "n": claim.notes or "",
                "cid": claim.id,
                "pid": claim.project_id,
            },
        )


def index_chunk(engine: Engine, chunk: Any, project_id: int) -> None:
    with engine.begin() as conn:
        existing = _row_id(engine, "fts_chunks", "chunk_id", chunk.id)
        if existing:
            conn.execute(text("DELETE FROM fts_chunks WHERE rowid=:r"), {"r": existing})
        conn.execute(
            text(
                "INSERT INTO fts_chunks(rowid, text, locator, chunk_id, document_id, project_id)"
                " VALUES (:r,:t,:l,:cid,:did,:pid)"
            ),
            {
                "r": _next_rowid(engine),
                "t": chunk.text or "",
                "l": chunk.locator or "",
                "cid": chunk.id,
                "did": chunk.document_id,
                "pid": project_id,
            },
        )


def _next_rowid(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text("SELECT COALESCE(MAX(rowid),0)+1 FROM (SELECT rowid FROM fts_sources UNION ALL SELECT rowid FROM fts_claims UNION ALL SELECT rowid FROM fts_chunks)")).scalar() or 1)


def _row_id(engine: Engine, table: str, key_col: str, value: int) -> int | None:
    if not has_fts(engine):
        return None
    with engine.connect() as conn:
        return conn.execute(
            text(f"SELECT rowid FROM {table} WHERE {key_col}=:v LIMIT 1"), {"v": value}  # nosec B608 - table and key_col are internal constants
        ).scalar()


def has_fts(engine: Engine) -> bool:
    if engine.dialect.name != "sqlite":
        return False
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT count(*) FROM fts_sources LIMIT 1")).scalar()
        return True
    except Exception:
        return False


def search_sources(engine: Engine, project_id: int, query: str, limit: int = 50) -> list[int]:
    """Return research_source ids ranked by FTS relevance, or [] if FTS is absent."""
    match = _safe_match(query)
    if not match or not has_fts(engine):
        return []
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT source_id, bm25(fts_sources) AS rank FROM fts_sources"
                " WHERE fts_sources MATCH :q AND project_id=:p ORDER BY rank LIMIT :l"
            ),
            {"q": match, "p": project_id, "l": limit},
        ).fetchall()
    return [int(r[0]) for r in rows]


def search_chunks(engine: Engine, project_id: int, query: str, limit: int = 40) -> list[dict]:
    match = _safe_match(query)
    if not match or not has_fts(engine):
        return []
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT chunk_id, document_id, locator, bm25(fts_chunks) AS rank"
                " FROM fts_chunks WHERE fts_chunks MATCH :q AND project_id=:p"
                " ORDER BY rank LIMIT :l"
            ),
            {"q": match, "p": project_id, "l": limit},
        ).fetchall()
    return [
        {"chunk_id": int(r[0]), "document_id": int(r[1]), "locator": r[2], "rank": float(r[3])}
        for r in rows
    ]


def rebuild_all(engine: Engine) -> dict:
    """Re-index everything from the base tables (used after imports/migrations)."""
    from legalresearch.db import models

    if not has_fts(engine):
        return {"fts_enabled": False}
    counts = {"sources": 0, "claims": 0, "chunks": 0}
    with engine.connect() as conn:
        for table in ("fts_sources", "fts_claims", "fts_chunks"):
            conn.execute(text(f"DELETE FROM {table}"))  # nosec B608 - table is from the internal FTS table tuple
        conn.commit()
    from sqlalchemy.orm import Session

    with Session(engine) as session:
        for source in session.query(models.ResearchSource).all():
            index_source(engine, source)
            counts["sources"] += 1
        for claim in session.query(models.ExtractedClaim).all():
            index_claim(engine, claim)
            counts["claims"] += 1
        chunk_rows = session.execute(
            text(
                "SELECT c.id, c.document_id, c.locator, c.text, d.project_id"
                " FROM document_chunks c JOIN documents d ON d.id = c.document_id"
            )
        ).fetchall()

        class _Chunk:
            pass

        for row in chunk_rows:
            obj = _Chunk()
            obj.id, obj.document_id, obj.locator, obj.text, obj.project_id = row
            index_chunk(engine, obj, int(row[4]))
            counts["chunks"] += 1
    return {"fts_enabled": True, **counts}
