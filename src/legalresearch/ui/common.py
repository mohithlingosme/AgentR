"""Shared plumbing for the LexResearch AI dashboard.

Everything here is deliberately side-effect-light: one SQLAlchemy session per
Streamlit session, no network calls, no pandas (the pinned NumPy build in this
environment prints an import-time incompatibility traceback that would pollute
the server log), and one place where the standing status banner is composed.
"""
from __future__ import annotations

import csv
import io
import json
import re
import traceback
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Sequence

import streamlit as st

from legalresearch.config import get_settings
from legalresearch.db.base import db_stats, get_session_factory, init_schema
from legalresearch.domain.enums import ApprovalGate, ApprovalState, VerificationStatus

# ---------------------------------------------------------------------------
# Session / engine lifecycle
# ---------------------------------------------------------------------------

_STATE_KEY = "_lrp_engine"
_PROJECT_KEY = "selected_project_id"
_SCHEMA_KEY = "_lrp_schema"
TABLE_FALLBACK_KEY = "_lrp_table_fallback_noted"
_KEY_SEQ = "_lrp_widget_key_seq"
PROJECT_KEY = _PROJECT_KEY
SCHEMA_KEY = _SCHEMA_KEY


def settings():
    return get_settings()


def open_session():
    """One session per Streamlit session, re-opened if the DB target changes."""
    holder = st.session_state.setdefault(_STATE_KEY, {})
    url = get_settings().database_url
    sess = holder.get("session")
    if sess is not None and holder.get("url") != url:
        try:
            sess.close()
        except Exception:  # pragma: no cover - defensive
            pass
        sess = None
    if sess is None:
        sess = get_session_factory()()
        holder["session"] = sess
        holder["url"] = url
    return sess


def close_session() -> None:
    holder = st.session_state.get(_STATE_KEY) or {}
    sess = holder.pop("session", None)
    if sess is not None:
        try:
            sess.close()
        except Exception:  # pragma: no cover - defensive
            pass


def release_session(session=None) -> None:
    """Give the pooled connection back at the end of one script run.

    The Session object stays cached for the next run; only its connection is
    returned. Holding a connection between runs starves the pool, which is the
    one failure mode a reader of this app would experience as a hang.
    """
    if session is None:
        holder = st.session_state.get(_STATE_KEY) or {}
        session = holder.get("session")
    if session is not None:
        try:
            session.close()
        except Exception:  # pragma: no cover - defensive
            pass


def ensure_schema() -> dict[str, Any]:
    """Create tables if missing; result is cached for the Streamlit session."""
    cached = st.session_state.get(_SCHEMA_KEY)
    if isinstance(cached, dict):
        return cached
    info: dict[str, Any] = {}
    try:
        info = init_schema()
        info["ok"] = True
    except Exception as exc:
        info = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    st.session_state[_SCHEMA_KEY] = info
    return info


def commit(session) -> tuple[bool, str]:
    try:
        session.commit()
        return True, ""
    except Exception as exc:
        try:
            session.rollback()
        except Exception:
            pass
        return False, f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------
# Error guarding
# ---------------------------------------------------------------------------


@contextmanager
def guard(label: str) -> Iterator[None]:
    """Render an explanatory error box instead of leaking a traceback."""
    try:
        yield
    except Exception as exc:  # noqa: BLE001 - the whole point is to surface it
        st.error(f"{label} could not be displayed: {type(exc).__name__}: {exc}")
        with st.expander("Technical detail", expanded=False):
            st.code(traceback.format_exc(limit=8), language="text")


def attempt(label: str, fn: Callable[..., Any], *args, default: Any = None, **kw):
    """Call a service function; return (value, error_text)."""
    try:
        return fn(*args, **kw), ""
    except Exception as exc:  # noqa: BLE001
        return default, f"{label}: {type(exc).__name__}: {exc}"


def exception_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------

_MISSING = "—"


def clip(value: Any, limit: int = 160) -> str:
    text = str(value).replace("\n", " ").strip()
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 1)].rstrip() + "…"


def cell(value: Any) -> Any:
    """Coerce to something st.dataframe can serialise without pyarrow drama."""
    if value is None:
        return _MISSING
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float, str)):
        return clip(value, 400) if isinstance(value, str) else value
    if isinstance(value, (datetime, date)):
        return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (list, tuple, set)):
        parts = [_MISSING if v is None else (v if isinstance(v, str) else json.dumps(v, default=str, ensure_ascii=False)) for v in value]
        return clip(", ".join(str(p) for p in parts), 240)
    if isinstance(value, dict):
        return clip(json.dumps(value, default=str, ensure_ascii=False), 240)
    return clip(str(value), 240)


def normalise_rows(rows: Iterable[Any], columns: Sequence[str] | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    rows = list(rows or [])
    if not rows:
        return out
    if columns is None:
        seen: list[str] = []
        for row in rows:
            if isinstance(row, dict):
                for k in row:
                    if k not in seen:
                        seen.append(k)
        columns = seen
    for row in rows:
        if not isinstance(row, dict):
            row = {"value": row}
        out.append({str(c): cell(row.get(c)) for c in columns})
    return out


def show_table(rows: Iterable[Any], columns: Sequence[str] | None = None, *, empty_note: str = "") -> None:
    data = normalise_rows(rows, columns)
    if not data:
        st.caption(empty_note or "No rows.")
        return
    render_table(data)


def render_table(data: list[dict[str, Any]]) -> bool:
    """Draw a normalised row list. Falls back to a text table when Arrow is unusable.

    `st.dataframe` needs pyarrow, and a NumPy/pyarrow mismatch is exactly the kind of
    local breakage that must not swallow a view: the rows are still shown, as text, with
    the reason stated instead of a silent blank.
    """
    try:
        st.dataframe(data, hide_index=True)
        return True
    except Exception as exc:  # noqa: BLE001 - serialiser unavailable, not a data problem
        _note_table_fallback(exc)
        markdown_table(data)
        return False


def _note_table_fallback(exc: BaseException | None = None) -> None:
    if st.session_state.get(TABLE_FALLBACK_KEY):
        return
    st.session_state[TABLE_FALLBACK_KEY] = True
    reason = f" ({type(exc).__name__}: {exc})" if exc is not None else ""
    st.info(
        "Tables are shown as text on this page. The Arrow bridge this Python build uses for "
        f"`st.dataframe` is unavailable{reason}, and a table that cannot be serialised should not become a blank "
        "box. Nothing is filtered or estimated by this fallback; use the CSV downloads for the exact values."
    )


def markdown_table(data: list[dict[str, Any]], *, max_rows: int = 120, clip_at: int = 140) -> None:
    if not data:
        st.caption("No rows.")
        return
    columns = list(data[0].keys())

    def escape(value: Any) -> str:
        text = str(value if value is not None else _MISSING).replace("|", "\\|").replace("\n", " ").strip()
        return clip(text, clip_at) or _MISSING

    lines = ["| " + " | ".join(escape(c) for c in columns) + " |",
             "| " + " | ".join("---" for _ in columns) + " |"]
    for row in data[:max_rows]:
        lines.append("| " + " | ".join(escape(row.get(c)) for c in columns) + " |")
    st.markdown("\n".join(lines))
    if len(data) > max_rows:
        st.caption(f"Text view shows the first {max_rows} of {len(data)} row(s); the remainder is in the CSV export.")


def money(value: Any, currency: str = "INR") -> str:
    try:
        return f"{currency} {float(value):,.2f}"
    except (TypeError, ValueError):
        return _MISSING


def pct(value: Any) -> str:
    try:
        return f"{float(value) * 100:.0f}%"
    except (TypeError, ValueError):
        return _MISSING


def status_phrase(raw: Any) -> str:
    if raw in (None, ""):
        return _MISSING
    return str(raw).replace("_", " ").title()


def csv_bytes(rows: Iterable[Any], columns: Sequence[str] | None = None) -> bytes:
    rows = [r if isinstance(r, dict) else {"value": r} for r in (rows or [])]
    if columns is None:
        seen: list[str] = []
        for row in rows:
            for k in row:
                if k not in seen:
                    seen.append(k)
        columns = seen or ["value"]
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(columns), extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({c: ("" if row.get(c) is None else row.get(c)) for c in columns})
    return buf.getvalue().encode("utf-8-sig")


def unique_key(base: str) -> str:
    """Make a widget key safe to use more than once in the same script run.

    Two elements with the same key abort the whole tab, and several sections of
    this app legitimately offer the same export (the authority matrix is printed
    for binding, soft-law and commentary sources). Downloads hold no user state,
    so a numbered suffix costs nothing.
    """
    seq = st.session_state.setdefault(_KEY_SEQ, {})
    try:
        n = int(seq.get(base, 0)) + 1
    except (TypeError, ValueError):  # pragma: no cover - defensive
        n = 1
    seq[base] = n
    return base if n == 1 else f"{base}#{n}"


def download_csv(rows: Iterable[Any], columns: Sequence[str] | None, file_name: str,
                 label: str = "Download CSV", *, key: str | None = None) -> None:
    rows = list(rows or [])
    if not rows:
        st.caption(f"{label}: nothing to export yet.")
        return
    st.download_button(
        label,
        data=csv_bytes(rows, columns),
        file_name=file_name,
        mime="text/csv",
        key=unique_key(key or f"dl_{file_name}"),
    )


# ---------------------------------------------------------------------------
# Empty states
# ---------------------------------------------------------------------------


def empty_state(heading: str, why: str, *next_steps: str) -> None:
    st.info(heading)
    st.caption(why)
    for step in next_steps:
        if step:
            st.caption(f"• {step}")


# ---------------------------------------------------------------------------
# Project selection
# ---------------------------------------------------------------------------


def select_project(session) -> Any | None:
    """Sidebar project picker persisted in st.session_state."""
    from legalresearch.services import projects as project_svc

    rows, err = attempt("list_projects", project_svc.list_projects, session, limit=200, default=[])
    if err:
        st.sidebar.error(f"Projects could not be listed: {err}")
        return None
    if not rows:
        st.sidebar.info("No projects in this database yet.")
        return None

    options = {r.id: f"{r.code} · {clip(r.title, 48)}" for r in rows}
    current = st.session_state.get(_PROJECT_KEY)
    valid_ids = list(options)
    if current not in valid_ids:
        st.session_state[_PROJECT_KEY] = valid_ids[0]
        current = valid_ids[0]
    picked = st.sidebar.selectbox(
        "Active project",
        valid_ids,
        index=valid_ids.index(current),
        format_func=lambda pid: options.get(pid, str(pid)),
        key="ui_project_selector",
        help="Persisted in st.session_state; every workspace tab reads this project.",
    )
    st.session_state[_PROJECT_KEY] = picked
    row = next((r for r in rows if r.id == picked), None)
    if row is None:
        return None
    # re-attach through the identity map so relationship loads work
    try:
        return project_svc.get_project(session, row.id)
    except Exception:  # pragma: no cover - identity map already loaded
        return row


# ---------------------------------------------------------------------------
# Human actor
# ---------------------------------------------------------------------------


def human_actor(key: str, label: str = "Your name (the human taking responsibility)") -> str:
    return st.text_input(label, key=f"actor_{key}", help="Recorded as verified_by / approved_by. Nothing is marked verified without it.").strip()


# ---------------------------------------------------------------------------
# Status banner (always visible)
# ---------------------------------------------------------------------------

DISCLAIMER_LINES = [
    "Every artefact here is a working draft. It is not a finished manuscript and it has not been submitted anywhere.",
    "No originality certificate exists. Originality findings are machine assessments awaiting a named human decision.",
    "Nothing has been sent to any journal or editor, and no payment has been made, by this platform.",
]


def cost_summary(session, project) -> dict[str, Any]:
    from legalresearch.cost.ledger import CostController

    try:
        return CostController(session, project.id).summary().as_dict()
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def status_banner(session, project, sdb: dict[str, Any] | None = None) -> None:
    """The mandatory always-visible state banner: budget, paid APIs, offline, disclaimer."""
    s = get_settings()
    schema = sdb or {}
    lines: list[str] = []

    if schema and schema.get("ok") is False:
        lines.append(f"**Database:** could not be initialised ({schema.get('error')}).")
    elif schema:
        lines.append(f"**Database:** `{Path(s.database_path).name}` · {schema.get('table_count', '?')} tables · FTS5 {'on' if schema.get('fts_enabled') else 'off'}.")
    else:
        lines.append(f"**Database:** `{Path(s.database_path).name}`.")

    if project is not None:
        cost = cost_summary(session, project)
        if cost.get("error"):
            lines.append(f"**Budget:** unavailable — {cost['error']}")
        else:
            spent = float(cost.get("spent_inr") or 0.0)
            ceiling = float(cost.get("budget_max_inr") or 0.0)
            remaining = float(cost.get("remaining_inr") or 0.0)
            paid = float(cost.get("paid_api_spent_inr") or 0.0)
            paid_ceiling = float(cost.get("paid_api_budget_inr") or 0.0)
            warning = "\n\n**Budget warning:** spend is at or above the configured warning threshold." if cost.get("warning") else ""
            lines.append(
                f"**Budget:** {money(spent)} of {money(ceiling)} spent, {money(remaining)} remaining "
                f"(committed/estimated {money(cost.get('estimated_inr'))}). Paid-API spend {money(paid)} of {money(paid_ceiling)}.{warning}"
            )
            lines.append(f"**Stage:** {status_phrase(project.current_stage)} · **Status:** {status_phrase(project.status)}.")

    paid_state = "**Paid APIs:** ENABLED by environment" if s.allow_paid_apis else "**Paid APIs:** disabled"
    detail = f" (ceiling {money(s.default_paid_api_budget_inr)}; every paid call still needs an approval record before a run)." if s.allow_paid_apis else "."
    lines.append(paid_state + detail)

    if s.offline_mode:
        lines.append("**Network:** offline mode — no provider is contacted; views show captured/cached material only.")
    else:
        try:
            paid_list = list(s.paid_providers_enabled() or [])
        except Exception:  # noqa: BLE001
            paid_list = []
        suffix = f" Paid providers switched on: {', '.join(paid_list)}." if paid_list else " No paid provider is switched on."
        lines.append("**Network:** online mode permitted; provider runs only happen inside a pipeline run you start, never while rendering this page." + suffix)

    if s.llm_backend in (None, "", "none"):
        lines.append("**LLM:** backend `none` — analytical steps fall back to deterministic drafting and are labelled as such.")
    else:
        lines.append(f"**LLM:** backend `{s.llm_backend}` (model `{s.ollama_model}`). Manuscript text is only sent out if `LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM` is set; it currently is {s.allow_manuscript_text_to_external_llm}.")

    with st.container(border=True):
        st.markdown("\n\n".join(lines))
        st.caption("**Standing disclaimer** — " + " ".join(DISCLAIMER_LINES))


# ---------------------------------------------------------------------------
# Publication readiness (UI-derived; the stored column is never written)
# ---------------------------------------------------------------------------


@dataclass
class ReadinessCheck:
    name: str
    weight: int
    met: bool
    detail: str


@dataclass
class Readiness:
    checks: list[ReadinessCheck] = field(default_factory=list)

    @property
    def score(self) -> int:
        total = sum(c.weight for c in self.checks) or 1
        got = sum(c.weight for c in self.checks if c.met)
        return round(100.0 * got / total)


def readiness(session, project) -> Readiness:
    from sqlalchemy import func, select

    from legalresearch.db import models
    from legalresearch.services import projects as project_svc

    r = Readiness()
    pid = project.id
    mirror = ((project.settings_overrides or {}).get("pipeline") or {}).get("steps") or {}

    def approved(gate: ApprovalGate) -> bool:
        try:
            return bool(project_svc.is_approved(session, pid, gate))
        except Exception:
            return False

    def count(model) -> int:
        try:
            return int(session.scalar(select(func.count()).select_from(model).where(model.project_id == pid)) or 0)
        except Exception:
            return 0

    lit = count(models.AcademicPaper)
    screened = 0
    try:
        screened = int(session.scalar(
            select(func.count()).select_from(models.AcademicPaper)
            .where(models.AcademicPaper.project_id == pid, models.AcademicPaper.screening_status.isnot(None),
                   models.AcademicPaper.screening_status != "")
        ) or 0)
    except Exception:
        pass
    r.checks.append(ReadinessCheck("Literature screened", 12, screened > 0, f"{lit} records collected, {screened} screened"))

    authorities = count(models.LegalAuthority)
    verified_auth = 0
    try:
        verified_auth = int(session.scalar(
            select(func.count()).select_from(models.LegalAuthority)
            .where(models.LegalAuthority.project_id == pid, models.LegalAuthority.verification_status == VerificationStatus.VERIFIED.value)
        ) or 0)
    except Exception:
        pass
    r.checks.append(ReadinessCheck("Legal authorities verified by a named human", 18, verified_auth > 0, f"{authorities} authorities, {verified_auth} VERIFIED"))

    from legalresearch.legal import statutes as statute_svc

    unconfirmed, err = attempt("unconfirmed_authorities", statute_svc.unconfirmed_authorities, session, pid, default=[])
    clear = (not err) and not unconfirmed
    r.checks.append(ReadinessCheck("No unconfirmed authority relied on as binding", 15, clear,
                                   ("error: " + err) if err else (f"{len(unconfirmed)} still unconfirmed" if unconfirmed else "none outstanding")))

    claims = count(models.ExtractedClaim)
    from legalresearch.evidence import harvest as harvest_svc

    gaps, err2 = attempt("claim_gaps", harvest_svc.claim_gaps, session, pid, default={})
    unsupported = len((gaps or {}).get("without_supporting_evidence") or []) if not err2 else claims
    r.checks.append(ReadinessCheck("Every claim has ledger evidence", 20, claims > 0 and unsupported == 0,
                                   (f"{claims} claims, {unsupported} without supporting evidence" if claims else "no claims recorded yet")))

    ms = count(models.ManuscriptVersion)
    r.checks.append(ReadinessCheck("Manuscript assembled", 10, ms > 0, f"{ms} manuscript version(s)"))

    integ = mirror.get("S29-citation-integrity") or mirror.get("S29") or {}
    blocking = integ.get("blocking") if isinstance(integ, dict) else None
    r.checks.append(ReadinessCheck("Citation integrity has no blocking issues", 10, bool(blocking is False),
                                   "no integrity run recorded" if blocking is None else f"blocking={blocking}"))

    review = count(models.ResearchReview)
    r.checks.append(ReadinessCheck("Peer-review pass exists", 5, review > 0, f"{review} review(s) on file"))

    journals = count(models.Journal)
    shortlisted = 0
    try:
        shortlisted = int(session.scalar(
            select(func.count()).select_from(models.Journal)
            .where(models.Journal.project_id == pid, models.Journal.shortlisted_rank.isnot(None))
        ) or 0)
    except Exception:
        pass
    r.checks.append(ReadinessCheck("Journal shortlist ranked", 5, shortlisted > 0, f"{journals} candidate journals, {shortlisted} ranked"))

    pkg = count(models.PublicationSubmission)
    r.checks.append(ReadinessCheck("Submission package prepared", 5, pkg > 0, f"{pkg} package(s) in the export directory"))

    final = approved(ApprovalGate.FINAL_MANUSCRIPT)
    r.checks.append(ReadinessCheck("Named human accepted the final manuscript", 15, final,
                                   "FINAL_MANUSCRIPT approval granted" if final else "no FINAL_MANUSCRIPT approval recorded"))
    return r


# ---------------------------------------------------------------------------
# Misc
# ---------------------------------------------------------------------------


def safe_path(p: Any) -> str:
    try:
        return str(Path(str(p)).resolve())
    except Exception:
        return str(p)


def dir_state(path: Path) -> str:
    p = Path(path)
    if not p.exists():
        return f"{p} (does not exist yet)"
    try:
        children = [c for c in p.iterdir() if c.is_file()]
    except Exception:
        return f"{p} (unreadable)"
    return f"{p} ({len(children)} file(s))"


def db_info() -> dict[str, Any]:
    try:
        return db_stats()
    except Exception as exc:  # noqa: BLE001
        return {"error": exception_text(exc)}


def read_rows(session, model, project_id: int, *, order: str | None = None, limit: int = 500) -> list[Any]:
    """Thin read helper for tables that have no dedicated service accessor."""
    from sqlalchemy import select

    stmt = select(model).where(model.project_id == project_id).limit(limit)
    if order and hasattr(model, order):
        stmt = stmt.order_by(getattr(model, order))
    return list(session.scalars(stmt).all())


def as_display(obj: Any, keys: Sequence[str]) -> dict[str, Any]:
    out = {}
    for k in keys:
        out[k] = getattr(obj, k, None)
    return out


def json_block(payload: Any, *, collapsed: bool = True, label: str = "Stored payload") -> None:
    if payload in (None, {}, [], ""):
        st.caption(f"{label}: none recorded.")
        return
    text = json.dumps(redact(payload), indent=2, default=str, ensure_ascii=False)
    if collapsed:
        with st.expander(label, expanded=False):
            st.code(clip(text, 20000), language="json")
    else:
        st.code(clip(text, 20000), language="json")


# ---------------------------------------------------------------------------
# Credential redaction (mirrors the API layer's rule; the UI never imports it)
# ---------------------------------------------------------------------------

_SECRET_KEY_PARTS = (
    "apikey", "api_key", "access_key", "secret", "token", "password", "passwd", "pwd",
    "credential", "authorization", "private_key", "sessiontoken", "cookie", "bearer",
    "auth", "signature", "x_amz", "connection_string", "dsn",
)
_SECRET_EXCEPTIONS = {"author", "authority", "authenticity", "authenticate"}
_SECRET_MASK = "***redacted***"


def looks_secret(name: Any) -> bool:
    """True when a key or field *name* suggests it holds a credential."""
    token = re.sub(r"[^a-z0-9]", "", str(name or "").lower())
    if not token:
        return False
    if token in _SECRET_EXCEPTIONS:
        return False
    return any(part in token for part in _SECRET_KEY_PARTS)


def redact(value: Any) -> Any:
    """Deep-copy a payload with credential-shaped entries masked, for display only."""
    if isinstance(value, dict):
        return {k: (_SECRET_MASK if looks_secret(k) else redact(v)) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [redact(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def approval_state_badge(state: Any) -> str:
    raw = getattr(state, "value", state)
    text = str(raw or ApprovalState.NOT_REQUIRED.value).replace("_", " ").title()
    return text


def kv_table(pairs: Iterable[tuple[str, Any]], *, label: str = "field") -> None:
    rows = [{"field": k, label: cell(v)} for k, v in pairs]
    render_table(rows)


def pipeline_mirror(project) -> dict[str, Any]:
    """Per-step summaries the handlers mirror onto the project row."""
    return (((getattr(project, "settings_overrides", None) or {}).get("pipeline") or {}).get("steps") or {})


def pipeline_mirror_row(project, code: str) -> dict[str, Any]:
    return dict(pipeline_mirror(project).get(code) or {})


def truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() not in ("", "0", "false", "no", "none", "not_analysed")
    return bool(value)
