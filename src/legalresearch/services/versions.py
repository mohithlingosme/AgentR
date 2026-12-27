"""Which revision of the shipped instructions produced a record.

Charter cards LRAI-PRD-006, LRAI-ENG-006 and LRAI-OPP-007 ask for the same property from three
directions: a claim, a candidate or a paragraph that came out of a model or a scorer has to say what
produced it. That needs five version families, not one:

``prompt_library``   the text a model was given
``query_templates``  how a search string was assembled
``screening_rules``  how a candidate was filtered, scored and de-duplicated
``model_profiles``   the context budget a call was given (LRAI-CFG-004)
``policy_versions``  the gate catalogue, the rubric and thresholds, the provider set

Every value is a content digest of the file that is installed on this machine, recorded as
``sha256:<16 hex>``, and each entry says which file it came from. It is deliberately *not* a release
number: nobody has to remember to bump anything, and a digest cannot stay correct while the text
under it changes. A comment-only edit moves a digest, which is stricter than behaviour requires and
is the right direction for evidence — two records sharing a digest provably ran identical instructions.

Four limits this module keeps visible:

* a record written before stamping existed reads ``untracked``. Today's digest is never retrofitted
  onto yesterday's row.
* a digest proves which code ran, not that its output was correct, and not that the configured model
  actually holds the context window it was sent — the profiles are declared budgets.
* the operator's own inputs are versioned elsewhere and are not duplicated here: the research profile
  and the charter are immutable rows (``ResearchProfileVersion``, ``ResearchCharterVersion``), recorded
  by id where they were used — the profile version on each discovery run, opportunity and candidate,
  the charter version on each research iteration. Execution tasks carry neither, which is the gap
  LRAI-ARCS-001 records.
* this module reads files and hashes text; it must not import the packages it fingerprints.
  ``llm`` already imports ``services``, so a ``services``-side import back into ``llm`` would create a
  mutual dependency that ``scripts/check_architecture.py`` refuses.
"""
from __future__ import annotations

import ast
import hashlib
import platform
import re
from pathlib import Path
from typing import Any

#: A record whose instructions can no longer be recovered. Not "unknown": the difference matters to
#: a reader, because `unknown` would suggest the system failed to look rather than that it existed
#: before looking was possible.
UNTRACKED = "untracked"

_ROOT = Path(__file__).resolve().parents[1]
PROMPT_LIBRARY = _ROOT / "llm" / "prompts" / "library.py"
MODEL_PROFILES = _ROOT / "llm" / "models.py"
QUERY_SOURCES = (_ROOT / "services" / "discovery.py", _ROOT / "planning" / "topics.py")
SCREENING_SOURCES = (_ROOT / "opportunities" / "service.py",)
ROQE_MODULE = _ROOT / "qualification" / "roqe.py"
GATE_POLICY = _ROOT / "domain" / "gates.py"

_CONSTANT = re.compile(r'^(RUBRIC_VERSION|THRESHOLDS_VERSION|ENGINE_VERSION)\s*=\s*"([^"]*)"',
                       re.MULTILINE)


def _digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def _file_digest(path: Path) -> str:
    text = _text(path)
    return _digest(text) if text else UNTRACKED


def _entry(version: str, derived_from: str, **extra: Any) -> dict[str, Any]:
    out = {"version": version, "derived_from": derived_from}
    out.update(extra)
    return out


def _prompt_calls(path: Path) -> dict[str, str]:
    """Map each prompt's `name=` to the digest of its constructor call, by parsing the source.

    Parsing rather than importing keeps this module off the `services` -> `llm` edge. A call the
    parser cannot recognise yields nothing, so the caller reports `untracked` instead of guessing.
    """
    text = _text(path)
    if not text:
        return {}
    try:
        tree = ast.parse(text)
    except SyntaxError:  # pragma: no cover - a broken source file is not a shipped build
        return {}
    found: dict[str, str] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or getattr(node.func, "id", "") != "Prompt":
            continue
        fields = {kw.arg: kw.value for kw in node.keywords if kw.arg}
        name = fields.get("name")
        if isinstance(name, ast.Constant) and isinstance(name.value, str):
            found[name.value] = _digest(ast.unparse(node))
    return found


# --------------------------------------------------------------------- prompts

def prompt_library_version(path: Path = PROMPT_LIBRARY) -> dict[str, Any]:
    """Digest of the file that defines every prompt this program can send."""
    calls = _prompt_calls(path)
    return _entry(_file_digest(path), f"content digest of {path.name} under llm/prompts/",
                  prompts=len(calls))


def prompt_version(name: str, path: Path = PROMPT_LIBRARY) -> str:
    """Digest for one prompt, so a record can be tied to the text that produced it."""
    if not name:
        return UNTRACKED
    return _prompt_calls(path).get(name, UNTRACKED)


# ----------------------------------------------------------------- model profiles

def model_profile_version(path: Path = MODEL_PROFILES) -> dict[str, Any]:
    """The declared per-task budgets. Declared, not measured against any model."""
    return _entry(_file_digest(path), f"content digest of {path.name} under llm/",
                  declared_not_probed=True)


# ---------------------------------------------------------------- query templates

def query_template_version(paths: tuple[Path, ...] = QUERY_SOURCES) -> dict[str, Any]:
    return _entry(_digest("|".join(_text(p) or "absent" for p in paths)),
                  "content digest of " + ", ".join(p.name for p in paths))


# -------------------------------------------------------------- screening rules

def screening_rule_version(paths: tuple[Path, ...] = SCREENING_SOURCES) -> dict[str, Any]:
    """What filters, scores and de-duplicates a candidate — including the code that merges rows."""
    return _entry(_digest("|".join(_text(p) or "absent" for p in paths)),
                  "content digest of " + ", ".join(p.name for p in paths),
                  rules=("normalise", "dedup_keys", "profile_screen", "avoid_terms"))


# ---------------------------------------------------------------- rubric + policy

def rubric_version(path: Path = ROQE_MODULE) -> dict[str, Any]:
    """The ids the ROQE scorer declares for itself, plus a digest of the file that declares them.

    The ids are what a methods section quotes; the digest is the guard that they were not quietly
    republished while keeping their name.
    """
    found = dict(_CONSTANT.findall(_text(path)))
    labels = {"rubric": "RUBRIC_VERSION", "thresholds": "THRESHOLDS_VERSION",
              "engine": "ENGINE_VERSION"}
    declared = {key: found.get(attr, UNTRACKED) for key, attr in labels.items()}
    return _entry(_file_digest(path), f"content digest of {path.name} under qualification/",
                  declared=declared)


def gate_policy_version(path: Path = GATE_POLICY) -> dict[str, Any]:
    """The gate catalogue, so a decision reads against the rules that were in force that day."""
    return _entry(_file_digest(path), f"content digest of {path.name} under domain/")


def provider_set_version() -> dict[str, Any]:
    """Which providers exist in this build. Ids and cost classes only — no network call."""
    from legalresearch.providers import registry

    try:
        rows = [{"id": a.id, "cost_class": str(getattr(a, "cost_class", ""))}
                for a in registry.all_adapters()]
    except Exception:  # pragma: no cover - adapter construction reads config only
        rows = []
    body = "\n".join(f"{r['id']}|{r['cost_class']}" for r in rows)
    return _entry(_digest(body) if body else UNTRACKED,
                  "digest of providers/registry adapter ids and cost classes", count=len(rows))


# ------------------------------------------------------------------------ whole

def snapshot() -> dict[str, Any]:
    """Everything a record should carry, computed from the files that are installed."""
    import legalresearch

    return {
        "app_version": legalresearch.__version__,
        "python": platform.python_version(),
        "prompt_library": prompt_library_version(),
        "query_templates": query_template_version(),
        "screening_rules": screening_rule_version(),
        "model_profiles": model_profile_version(),
        "rubric": rubric_version(),
        "gate_policy": gate_policy_version(),
        "providers": provider_set_version(),
        "note": ("Content digests of the instruction files as installed, not release tags. "
                 "'untracked' means the record predates stamping and cannot be attributed."),
    }


def compact() -> dict[str, Any]:
    """The flat id-only form, small enough to live inside a step payload or a run's inputs."""
    full = snapshot_cached()

    def ver(key: str) -> str:
        value = full.get(key)
        return value["version"] if isinstance(value, dict) else str(value or UNTRACKED)

    return {
        "app_version": full["app_version"],
        "prompt_library": ver("prompt_library"),
        "query_templates": ver("query_templates"),
        "screening_rules": ver("screening_rules"),
        "model_profiles": ver("model_profiles"),
        "rubric": full["rubric"]["declared"]["rubric"],
        "thresholds": full["rubric"]["declared"]["thresholds"],
        "gate_policy": ver("gate_policy"),
        "providers": ver("providers"),
    }


_CACHE: dict[str, Any] | None = None


def snapshot_cached() -> dict[str, Any]:
    """``snapshot`` once per process.

    The digests move only when a shipped file does, and a restart is the moment that can happen, so
    caching cannot hide a change. Stamping sits inside record-writing paths, where hashing a handful
    of source files per row would cost more than it informs.
    """
    global _CACHE
    if _CACHE is None:
        _CACHE = snapshot()
    return dict(_CACHE)


def call_stamp(prompt_name: str = "") -> dict[str, Any]:
    """Provenance for one model call: the library revision plus that prompt's own digest."""
    catalog = snapshot_cached()["prompt_library"]
    return {
        "prompt": prompt_name or "",
        "prompt_version": prompt_version(prompt_name) if prompt_name else UNTRACKED,
        "prompt_library_version": catalog["version"],
    }


def notes_line(extra: dict[str, Any] | None = None) -> str:
    """A one-line provenance string for a free-text column.

    ``search_query_logs`` has no JSON box for versions, and adding a migration for one annotation
    would move the schema head that four tests and six documents pin. A readable line in ``notes``
    keeps the claim checkable without pretending a column exists.
    """
    ids = compact()
    parts = [f"app={ids['app_version']}", f"query_templates={ids['query_templates']}",
             f"screening_rules={ids['screening_rules']}", f"providers={ids['providers']}"]
    for key, value in (extra or {}).items():
        parts.append(f"{key}={value}")
    return "provenance: " + " ".join(parts)


def readable_lines(stamp: dict[str, Any] | None) -> list[str]:
    """Plain-language lines for a UI or export, naming what is and is not known."""
    if not stamp:
        return [f"provenance: {UNTRACKED} — this record was written before version stamping existed"]
    out: list[str] = []
    for key in ("app_version", "prompt_library", "prompt_version", "query_templates",
                "screening_rules", "model_profiles", "rubric", "thresholds", "gate_policy",
                "providers"):
        value = stamp.get(key)
        if isinstance(value, dict):
            value = value.get("version")
        if value:
            out.append(f"{key}: {value}")
    profile = stamp.get("model_profile")
    if isinstance(profile, dict) and profile.get("key"):
        out.append(f"task profile: {profile['key']} "
                   f"({profile.get('context_window_tokens')} tokens context, "
                   f"{profile.get('max_output_tokens')} tokens output, declared not probed)")
    return out
