"""Safe, allowlisted management of the project's ``.env`` configuration.

The running application reads ``LRP_*`` variables into :class:`legalresearch.config.Settings`.
This module is the only writer for those variables. It never accepts an arbitrary environment
name or filesystem path: every editable variable is declared in :class:`SettingSpec` below and
every value is validated before it can reach the file.

Secrets are write-only. Their values are never included in a view, error, log line or audit row;
callers see only whether one is configured, where the effective value comes from, and whether a
saved change is waiting for a restart. Every saved change is reported as restart-required: the
process resolves its settings once at startup, so this module never claims a change is live.
"""
from __future__ import annotations

import json
import math
import os
import re
import stat
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import urlsplit

from legalresearch.config import PROJECT_ROOT, Settings, env_file_path

ENV_PREFIX = "LRP_"
_TRUE_WORDS = {"1", "true", "yes", "on"}
_FALSE_WORDS = {"0", "false", "no", "off"}
_LOOPBACK = {"127.0.0.1", "localhost", "::1"}
_SECRET_SUFFIXES = ("_api_key", "_access_key", "_token", "_secret", "_password")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_URL_SAFE_RE = re.compile(r"^[A-Za-z0-9_./:@+,=%?&~-]+$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_ZOTERO_LIBRARY_RE = re.compile(r"^(?:@me|[A-Za-z0-9_-]{1,64})$")
_EXT_RE = re.compile(r"^\.[a-z0-9]{1,16}$")
_ASSIGN_RE = re.compile(r"^(\s*(?:export\s+)?)([A-Za-z_][A-Za-z0-9_]*)(\s*=\s*)(.*)$")
_THREAD_LOCKS: dict[str, threading.RLock] = {}
_THREAD_LOCKS_GUARD = threading.Lock()
_LOCK_TIMEOUT_SECONDS = 10.0


class ConfigError(Exception):
    """A refusal with a stable code and a message safe to return to a client."""

    def __init__(self, code: str, message: str, *, status_code: int = 400,
                 errors: list[str] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.errors = list(errors or [])


# ------------------------------------------------------------------------ schema


GROUP_META: tuple[dict[str, str], ...] = (
    {"id": "general", "label": "General application settings",
     "description": "Identity, environment and orchestration switches for this installation."},
    {"id": "local_llm", "label": "Local LLM configuration",
     "description": "Which local model runs, its limits, and whether unattended steps may call it."},
    {"id": "ai_credentials", "label": "AI provider credentials",
     "description": "Hosted OpenAI-compatible endpoint details and API key. The key is write-only."},
    {"id": "academic", "label": "Academic research providers",
     "description": "Scholarly indexes that the registry actually implements, their switches and optional keys."},
    {"id": "legal", "label": "Legal research providers",
     "description": "Official statute, regulator, court and comparator sources implemented by the registry."},
    {"id": "storage", "label": "Storage and directory configuration",
     "description": "Where databases, uploads, exports, logs and backups live, and how long they are kept."},
    {"id": "network", "label": "Network and security configuration",
     "description": "Outbound HTTP policy, upload limits, API access and cross-origin rules."},
    {"id": "budget", "label": "Budget and spending controls",
     "description": "Project budget defaults and the paid-API kill switches. Paid calls also need a human gate."},
)

_GROUP_FIELDS: dict[str, tuple[str, ...]] = {
    "general": (
        "app_name", "environment", "debug", "currency", "default_jurisdiction",
        "enable_scheduler", "run_worker_in_process", "task_worker_threads", "task_max_attempts",
        "checkpoint_keep_versions",
    ),
    "local_llm": (
        "llm_backend", "ollama_base_url", "ollama_model", "ollama_timeout_seconds",
        "llm_max_output_tokens", "llm_temperature", "auto_run_llm_tasks",
        "allow_manuscript_text_to_external_llm", "allow_confidential_source_to_external_llm",
    ),
    "ai_credentials": (
        "openai_compatible_base_url", "openai_compatible_api_key",
        "openai_compatible_model", "openai_compatible_free_tier",
    ),
    "academic": (
        "researcher_email", "openalex_api_key", "crossref_polite",
        "doaj_api_key", "semantic_scholar_api_key", "enable_openalex",
        "enable_crossref", "enable_doaj", "enable_semantic_scholar",
        "enable_arxiv", "enable_ssrn", "enable_internet_archive",
        "enable_consensus", "consensus_api_key", "enable_zotero",
        "zotero_api_key", "zotero_library_id", "zotero_base_url",
    ),
    "legal": (
        "enable_india_code", "enable_e_gazette", "enable_rbi", "enable_sebi",
        "enable_ibbi", "enable_mca", "enable_meity", "enable_supreme_court",
        "enable_high_court", "high_court_default", "enable_eur_lex",
        "enable_sso_legislation", "enable_mas", "enable_courtlistener",
        "courtlistener_api_token",
    ),
    "storage": (
        "data_dir", "database_path", "upload_dir", "cache_dir", "output_dir",
        "log_dir", "export_dir", "backup_dir", "web_dir", "backup_retention",
        "backup_include_uploads", "log_level", "log_max_bytes",
        "log_backup_count", "cache_cleanup_days", "diagnostics_keep_reports",
    ),
    "network": (
        "http_timeout_seconds", "http_max_retries", "http_backoff_base_seconds",
        "user_agent", "respect_robots_txt", "offline_mode",
        "http_cache_ttl_seconds", "http_cache_max_mb", "request_min_interval_ms",
        "max_requests_per_run", "discovery_workers", "upload_max_mb",
        "allow_upload_extensions", "extraction_time_limit_seconds",
        "extraction_kill_grace_seconds", "extraction_isolate",
        "extraction_max_pdf_pages", "extraction_max_pdf_objects",
        "extraction_max_docx_blocks", "extraction_max_text_chars",
        "audit_log_retention_days", "api_require_key",
        "api_access_key", "operator_name", "api_cors_origins",
    ),
    "budget": (
        "default_project_budget_inr", "default_paid_api_budget_inr",
        "allow_paid_apis", "require_approval_for_any_paid_call",
        "max_single_paid_call_inr", "max_run_spend_inr",
        "global_spend_ceiling_inr", "spend_warning_threshold",
    ),
}

_TEXT: dict[str, tuple[str, str]] = {
    "app_name": ("Application name", "Name shown in the API identity and local interfaces."),
    "environment": ("Environment", "Deployment label: development, staging or production."),
    "debug": ("Debug mode", "Verbose diagnostic behaviour. Keep off for normal research work."),
    "currency": ("Currency", "Three-letter currency code used for budget displays (default INR)."),
    "default_jurisdiction": ("Default jurisdiction", "Jurisdiction pre-filled for new research projects."),
    "enable_scheduler": ("Enable scheduler", "Allow the timer process to run scheduled maintenance jobs. Off by default."),
    "run_worker_in_process": ("Run queue worker in-process", "Let the API process host the background flow worker. Restart required."),
    "task_max_attempts": ("Task maximum attempts", "How many times a failed pipeline task may be retried."),
    "task_worker_threads": ("Queue worker threads", "How many queue-worker threads this process runs. Each holds its own lease; a declared task pool caps how many of them may work the same pool at once. Restart required."),
    "checkpoint_keep_versions": ("Checkpoint versions to keep", "How many earlier checkpoints are retained per task."),
    "llm_backend": ("LLM backend", "Model path: none (deterministic only), local ollama, or hosted openai_compatible."),
    "ollama_base_url": ("Ollama base URL", "Loopback address of the local Ollama service. Non-loopback hosts are refused."),
    "ollama_model": ("Ollama model", "Exact local model name. An absent model is reported missing, never substituted."),
    "ollama_timeout_seconds": ("Ollama timeout (seconds)", "Maximum wait for one local generation request."),
    "openai_compatible_base_url": ("Hosted AI base URL", "HTTPS base URL of an OpenAI-compatible endpoint; provider URL policy applies."),
    "openai_compatible_api_key": ("Hosted AI API key", "Write-only API key for the OpenAI-compatible endpoint. Leave empty to keep unchanged."),
    "openai_compatible_model": ("Hosted AI model", "Model identifier requested from the OpenAI-compatible endpoint."),
    "openai_compatible_free_tier": ("Assert hosted endpoint is free tier", "Operator assertion that the endpoint has no billing; required for paid APIs to stay off."),
    "llm_max_output_tokens": ("Maximum output tokens", "Upper bound on tokens requested from a model."),
    "llm_temperature": ("Model temperature", "Sampling temperature between 0 and 2."),
    "auto_run_llm_tasks": ("Auto-run LLM tasks", "Whether unattended pipeline steps may call the configured model."),
    "allow_manuscript_text_to_external_llm": ("Allow manuscript text to external LLM", "Explicit permission to send unpublished manuscript text to a remote endpoint."),
    "allow_confidential_source_to_external_llm": ("Allow confidential source text to external LLM", "Explicit permission to send confidential source material to a remote endpoint; still requires a destination-scoped SHARE_CONFIDENTIAL approval."),
    "researcher_email": ("Researcher contact email", "Optional contact address sent to polite scholarly API pools."),
    "openalex_api_key": ("OpenAlex API key", "Optional write-only key for OpenAlex; a key only raises rate limits."),
    "crossref_polite": ("Crossref polite pool", "Identify requests politely using the researcher contact email."),
    "doaj_api_key": ("DOAJ API key", "Optional write-only key for the Directory of Open Access Journals."),
    "semantic_scholar_api_key": ("Semantic Scholar API key", "Optional write-only key for Semantic Scholar."),
    "enable_openalex": ("Enable OpenAlex", "Include OpenAlex in scholarly discovery."),
    "enable_crossref": ("Enable Crossref", "Include Crossref in scholarly discovery."),
    "enable_doaj": ("Enable DOAJ", "Include DOAJ in scholarly discovery."),
    "enable_semantic_scholar": ("Enable Semantic Scholar", "Include Semantic Scholar in scholarly discovery."),
    "enable_arxiv": ("Enable arXiv", "Include arXiv preprints in scholarly discovery."),
    "enable_ssrn": ("Enable SSRN", "Allow metadata-only SSRN handling; HTML-heavy pages are not scraped."),
    "enable_internet_archive": ("Enable Internet Archive", "Include Internet Archive texts in scholarly discovery."),
    "enable_consensus": ("Enable Consensus", "Consensus is a subscription product: off by default and still subject to paid-api controls."),
    "consensus_api_key": ("Consensus API key", "Write-only key for Consensus. Off by default; enabling it does not bypass budget controls."),
    "enable_zotero": ("Enable Zotero", "Allow importing from your own Zotero library; never swept as a discovery source."),
    "zotero_api_key": ("Zotero API key", "Write-only key for the Zotero Web API. Not needed for the local desktop connector."),
    "zotero_library_id": ("Zotero library ID", "Library identifier: @me or numeric user ID, or a group key for a group library."),
    "zotero_base_url": ("Zotero base URL", "Empty for api.zotero.org, or http://127.0.0.1:23119 for the local Zotero desktop app."),
    "enable_india_code": ("Enable India Code", "Include the official India Code statute source."),
    "enable_e_gazette": ("Enable e-Gazette", "Include the official e-Gazette source."),
    "enable_rbi": ("Enable RBI", "Include Reserve Bank of India sources."),
    "enable_sebi": ("Enable SEBI", "Include Securities and Exchange Board of India sources."),
    "enable_ibbi": ("Enable IBBI", "Include Insolvency and Bankruptcy Board of India sources."),
    "enable_mca": ("Enable MCA", "Include Ministry of Corporate Affairs sources; some paths are metadata-only."),
    "enable_meity": ("Enable MeitY", "Include Ministry of Electronics and Information Technology sources."),
    "enable_supreme_court": ("Enable Supreme Court", "Include Supreme Court of India sources."),
    "enable_high_court": ("Enable High Court", "Include High Court portal discovery for configured courts."),
    "high_court_default": ("Default High Court", "Court code used when a query names no High Court. Only verified listings are readable."),
    "enable_eur_lex": ("Enable EUR-Lex", "Include EUR-Lex comparator sources."),
    "enable_sso_legislation": ("Enable Singapore Statutes Online", "Include Singapore Statutes Online comparator sources."),
    "enable_mas": ("Enable MAS", "Include Monetary Authority of Singapore sources; some content needs manual capture."),
    "enable_courtlistener": ("Enable CourtListener", "US case-law source. Off by default and requires a token to be usable."),
    "courtlistener_api_token": ("CourtListener API token", "Write-only token for CourtListener."),
    "data_dir": ("Data directory", "Root directory for local research data."),
    "database_path": ("Database path", "SQLite database file path. Changing it changes which database the app opens."),
    "upload_dir": ("Upload directory", "Directory for uploaded research documents."),
    "cache_dir": ("Cache directory", "Directory for cached provider responses and model output."),
    "output_dir": ("Output directory", "Directory for generated research outputs."),
    "log_dir": ("Log directory", "Directory for application log files."),
    "export_dir": ("Export directory", "Directory for manuscript and package exports."),
    "backup_dir": ("Backup directory", "Directory for verified database backups."),
    "web_dir": ("Web client directory", "Optional built React client directory. Empty serves JSON only."),
    "backup_retention": ("Backup retention", "Number of successful backups to keep. Zero disables pruning."),
    "backup_include_uploads": ("Include uploads in backups", "Keep uploaded source documents inside backup bundles."),
    "log_level": ("Log level", "Minimum severity written to logs: DEBUG, INFO, WARNING, ERROR or CRITICAL."),
    "log_max_bytes": ("Log maximum bytes", "Rotation size threshold for each log file."),
    "log_backup_count": ("Log backup count", "Number of rotated log files kept."),
    "cache_cleanup_days": ("Cache cleanup days", "Remove cache entries untouched for this many days. Zero disables cleanup."),
    "diagnostics_keep_reports": ("Diagnostics reports to keep", "How many stored diagnostic reports are retained."),
    "http_timeout_seconds": ("HTTP timeout (seconds)", "Per-request outbound timeout for provider calls."),
    "http_max_retries": ("HTTP maximum retries", "Retries for transient provider failures."),
    "http_backoff_base_seconds": ("HTTP backoff base (seconds)", "Base delay for exponential retry backoff."),
    "user_agent": ("User agent", "Identifying User-Agent sent to public provider endpoints."),
    "respect_robots_txt": ("Respect robots.txt", "Skip disallowed provider paths rather than bypassing them."),
    "offline_mode": ("Offline mode", "When on, no outbound provider request is made; local model work may still use cache."),
    "http_cache_ttl_seconds": ("HTTP cache TTL (seconds)", "How long cached provider responses remain valid."),
    "http_cache_max_mb": ("HTTP cache maximum (MB)", "Upper bound for the outbound response cache."),
    "request_min_interval_ms": ("Per-provider minimum interval (ms)", "JSON object mapping provider ids to minimum delay in milliseconds."),
    "max_requests_per_run": ("Maximum requests per run", "Shared provider request ceiling across discovery workers in one run."),
    "discovery_workers": ("Discovery workers", "Providers queried concurrently; each provider's queries stay sequential."),
    "upload_max_mb": ("Upload maximum (MB)", "Maximum size of one uploaded document."),
    "allow_upload_extensions": ("Allowed upload extensions", "Comma-separated extension allowlist, for example .pdf,.docx,.txt."),
    "extraction_time_limit_seconds": ("Extraction time limit (seconds)", "Wall-clock budget for parsing one document; the isolated parser process is terminated past it."),
    "extraction_kill_grace_seconds": ("Extraction kill grace (seconds)", "Extra seconds allowed before the isolated parser process is killed."),
    "extraction_isolate": ("Isolate PDF/DOCX parsers", "Run optional document parsers in a child process so crashes, hangs and memory spikes stay contained."),
    "extraction_max_pdf_pages": ("Maximum PDF pages", "PDFs with more pages are refused before any page text is read."),
    "extraction_max_pdf_objects": ("Maximum PDF objects", "PDFs with more cross-reference objects are refused before page access."),
    "extraction_max_docx_blocks": ("Maximum DOCX blocks", "DOCX files with more paragraph/table blocks are refused before text extraction."),
    "extraction_max_text_chars": ("Maximum extracted characters", "Extracted text beyond this character count is truncated and reported as a partial extraction."),
    "audit_log_retention_days": ("Audit log retention (days)", "How long request and decision audit rows are retained."),
    "api_require_key": ("Require API key", "Require the configured X-API-Key on API requests. Restart required."),
    "api_access_key": ("API access key", "Write-only key checked when LRP_API_REQUIRE_KEY is enabled."),
    "operator_name": ("Local operator name", "Canonical human allowed to sign human-only decisions. Empty accepts any named, non-machine human."),
    "api_cors_origins": ("Allowed CORS origins", "Comma-separated HTTP(S) origins allowed cross-origin. Empty disables CORS."),
    "default_project_budget_inr": ("Default project budget (INR)", "Starting research budget for a new project; must be non-negative."),
    "default_paid_api_budget_inr": ("Default paid-API budget (INR)", "Starting paid-API allowance; must be non-negative and zero by default."),
    "allow_paid_apis": ("Allow paid APIs", "Global paid-call kill switch. Off by default; enabling does not bypass project approval."),
    "require_approval_for_any_paid_call": ("Require approval for paid calls", "Every chargeable call still requires a human-approved gate."),
    "max_single_paid_call_inr": ("Maximum single paid call (INR)", "Per-call ceiling for a chargeable request. Zero allows no paid call."),
    "max_run_spend_inr": ("Maximum run spend (INR)", "Optional money ceiling for one run; zero means no separate run cap beyond the project ceiling."),
    "global_spend_ceiling_inr": ("Global spend ceiling (INR)", "Optional platform-wide committed-spend ceiling across all projects; zero disables the extra cap."),
    "spend_warning_threshold": ("Spend warning threshold", "Fraction of the project budget at which a warning is shown (0 to 1)."),
}

_SECRET_FIELDS = {name for name in Settings.model_fields
                  if name.lower().endswith(_SECRET_SUFFIXES)}

_URL_FIELDS = {"ollama_base_url", "openai_compatible_base_url", "zotero_base_url"}
_PATH_FIELDS = {
    "data_dir", "database_path", "upload_dir", "cache_dir", "output_dir",
    "log_dir", "export_dir", "backup_dir", "web_dir",
}
_LIST_FIELDS = {"allow_upload_extensions"}
_JSON_FIELDS = {"request_min_interval_ms"}
_OPTIONAL_FIELDS = {
    "researcher_email", "zotero_library_id", "zotero_base_url",
    "openai_compatible_base_url", "openai_compatible_model", "web_dir",
    "api_cors_origins", "api_access_key", "operator_name", *_SECRET_FIELDS,
}

_ENUM_CHOICES: dict[str, list[str]] = {
    "environment": ["development", "staging", "production"],
    "llm_backend": ["none", "ollama", "openai_compatible"],
    "log_level": ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"],
}


def _court_choices() -> list[str]:
    try:
        from legalresearch.providers.legal.high_court import configured_courts

        choices = sorted({str(c) for c in configured_courts() if str(c).strip()})
        if choices:
            return choices
    except Exception:
        pass
    return ["bombay", "delhi", "madras"]


_ENUM_CHOICES["high_court_default"] = _court_choices()

_NUMERIC_BOUNDS: dict[str, tuple[float | None, float | None]] = {
    "default_project_budget_inr": (0.0, 1_000_000.0),
    "default_paid_api_budget_inr": (0.0, 1_000_000.0),
    "max_single_paid_call_inr": (0.0, 1_000_000.0),
    "max_run_spend_inr": (0.0, 1_000_000.0),
    "global_spend_ceiling_inr": (0.0, 1_000_000_000.0),
    "spend_warning_threshold": (0.0, 1.0),
    "http_timeout_seconds": (1, 600),
    "http_max_retries": (0, 10),
    "http_backoff_base_seconds": (0.0, 60.0),
    "http_cache_ttl_seconds": (0, 31_536_000),
    "http_cache_max_mb": (0, 102_400),
    "max_requests_per_run": (1, 100_000),
    "discovery_workers": (1, 32),
    "ollama_timeout_seconds": (1, 3600),
    "llm_max_output_tokens": (1, 100_000),
    "llm_temperature": (0.0, 2.0),
    "task_max_attempts": (1, 20),
    "task_worker_threads": (1, 8),
    "checkpoint_keep_versions": (1, 100),
    "backup_retention": (0, 1000),
    "log_max_bytes": (1024, 1_073_741_824),
    "log_backup_count": (0, 100),
    "cache_cleanup_days": (0, 3650),
    "diagnostics_keep_reports": (0, 1000),
    "upload_max_mb": (1, 1024),
    "extraction_time_limit_seconds": (0.05, 3600.0),
    "extraction_kill_grace_seconds": (0.0, 60.0),
    "extraction_max_pdf_pages": (1, 100_000),
    "extraction_max_pdf_objects": (1, 10_000_000),
    "extraction_max_docx_blocks": (1, 1_000_000),
    "extraction_max_text_chars": (1000, 200_000_000),
    "audit_log_retention_days": (1, 36500),
}

_INPUT_TYPE_OVERRIDES: dict[str, str] = {
    "ollama_base_url": "url",
    "openai_compatible_base_url": "url",
    "zotero_base_url": "url",
    "api_cors_origins": "text",
    "high_court_default": "select",
    "log_level": "select",
}


@dataclass(frozen=True)
class SettingSpec:
    field: str
    env_name: str
    group: str
    label: str
    description: str
    input_type: str
    secret: bool
    required: bool
    default: Any
    default_canonical: Any
    validation: dict[str, Any]
    restart_required: bool = True


def _field_default(field_name: str) -> Any:
    info = Settings.model_fields[field_name]
    if info.default_factory is not None:
        return info.default_factory()
    return info.default


def _default_display(field_name: str, value: Any) -> Any:
    if field_name in _SECRET_FIELDS:
        return None
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, (tuple, list)):
        return ",".join(str(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True, separators=(",", ":"))
    return value


def _input_type(field_name: str, annotation: Any, secret: bool, kind: str) -> str:
    if secret:
        return "password"
    if field_name in _INPUT_TYPE_OVERRIDES:
        return _INPUT_TYPE_OVERRIDES[field_name]
    if field_name in _ENUM_CHOICES:
        return "select"
    if field_name in _URL_FIELDS:
        return "url"
    if field_name in _PATH_FIELDS:
        return "path"
    if field_name in _LIST_FIELDS:
        return "list"
    if field_name in _JSON_FIELDS:
        return "json"
    if kind == "boolean":
        return "boolean"
    if kind in {"integer", "number"}:
        return "number"
    return "text"


def _validation_meta(field_name: str, annotation: Any, kind: str) -> dict[str, Any]:
    meta: dict[str, Any] = {"type": kind, "min": None, "max": None,
                            "choices": None, "pattern": None, "rules": []}
    rules: list[str] = []
    if kind == "boolean":
        rules.append("Boolean: true/false (also accepted: 1/0, yes/no, on/off).")
    elif kind == "integer":
        low, high = _NUMERIC_BOUNDS.get(field_name, (None, None))
        meta["min"], meta["max"] = low, high
        if low is not None and high is not None:
            rules.append(f"Whole number between {low} and {high}.")
        elif low is not None:
            rules.append(f"Whole number of at least {low}.")
        else:
            rules.append("Whole number.")
    elif kind == "number":
        low, high = _NUMERIC_BOUNDS.get(field_name, (None, None))
        meta["min"], meta["max"] = low, high
        if field_name == "spend_warning_threshold":
            rules.append("Number between 0 and 1 (fraction of project budget).")
        elif low is not None and high is not None:
            rules.append(f"Number between {low} and {high}.")
        elif low is not None:
            rules.append(f"Number of at least {low}.")
        else:
            rules.append("Finite number.")
    elif kind == "enum":
        choices = _ENUM_CHOICES[field_name]
        meta["choices"] = choices
        rules.append("One of: " + ", ".join(choices) + ".")
    elif kind == "url":
        rules.append("Valid http(s) URL without embedded credentials, query or fragment.")
        if field_name == "ollama_base_url":
            rules.append("Local-service policy: loopback host only (127.0.0.1, localhost or ::1).")
        elif field_name == "zotero_base_url":
            rules.append("Empty uses api.zotero.org; HTTP is allowed only for 127.0.0.1:23119; remote hosts must be HTTPS and pass the provider URL policy.")
        else:
            rules.append("HTTPS for remote hosts; private, loopback and metadata addresses refused by the provider URL policy.")
    elif kind == "path":
        rules.append("Path with no NUL/control characters or '..' segments; relative paths resolve against the project root.")
    elif kind == "list":
        rules.append("Comma-separated extensions such as .pdf,.docx; at most 32, each dot plus letters/digits.")
    elif kind == "json":
        rules.append("JSON object mapping known provider ids to whole milliseconds between 0 and 600000.")
    elif kind == "secret":
        rules.append("Secret string; no whitespace or control characters; stored safely quoted and never returned by any API response.")
    else:
        if field_name == "currency":
            meta["pattern"] = "^[A-Z]{3}$"
            rules.append("Three uppercase letters (ISO currency code).")
        elif field_name == "researcher_email":
            rules.append("Empty, or an email address (name@domain.tld).")
        elif field_name == "zotero_library_id":
            rules.append("Empty, '@me', a numeric user ID, or a group/library key of letters, digits, _ or -.")
        elif field_name == "api_cors_origins":
            rules.append("Empty, or comma-separated http(s) origins with a host and no credentials, path or wildcard.")
        else:
            if field_name in _OPTIONAL_FIELDS:
                rules.append("Single-line text; may be empty.")
            else:
                rules.append("Non-empty single-line text; no control characters.")
    return {**meta, "rules": rules}


def _kind_for(field_name: str, annotation: Any) -> str:
    if field_name in _SECRET_FIELDS:
        return "secret"
    if field_name in _ENUM_CHOICES:
        return "enum"
    if field_name in _URL_FIELDS:
        return "url"
    if field_name in _PATH_FIELDS:
        return "path"
    if field_name in _LIST_FIELDS:
        return "list"
    if field_name in _JSON_FIELDS:
        return "json"
    if annotation is bool:
        return "boolean"
    if annotation is int:
        return "integer"
    if annotation is float:
        return "number"
    return "string"


def _build_schema() -> dict[str, SettingSpec]:
    schema: dict[str, SettingSpec] = {}
    for group_id, names in _GROUP_FIELDS.items():
        for name in names:
            if name not in Settings.model_fields:
                raise RuntimeError(f"configuration schema names unknown setting {name!r}")
            if name in schema:
                raise RuntimeError(f"configuration schema declares {name!r} twice")
            info = Settings.model_fields[name]
            annotation = info.annotation
            kind = _kind_for(name, annotation)
            secret = name in _SECRET_FIELDS
            label, description = _TEXT[name]
            raw_default = _field_default(name)
            display_default = None if secret else _default_display(name, raw_default)
            spec_stub = SettingSpec(
                field=name, env_name=ENV_PREFIX + name.upper(), group=group_id,
                label=label, description=description,
                input_type=_input_type(name, annotation, secret, kind), secret=secret,
                required=name not in _OPTIONAL_FIELDS, default=display_default,
                default_canonical=None,
                validation=_validation_meta(name, annotation, kind),
            )
            if secret:
                canonical = ""
            else:
                raw_text = _display_to_input(name, raw_default)
                _, canonical = _normalize(spec_stub, raw_text)
            schema[name] = SettingSpec(
                field=name, env_name=spec_stub.env_name, group=group_id, label=label,
                description=description, input_type=spec_stub.input_type, secret=secret,
                required=spec_stub.required, default=display_default,
                default_canonical=canonical, validation=spec_stub.validation,
            )
    missing = set(Settings.model_fields) - set(schema)
    if missing:
        raise RuntimeError(f"configuration schema is missing settings: {sorted(missing)}")
    return schema


# --------------------------------------------------------------------- validation


def _display_to_input(field_name: str, value: Any) -> Any:
    if isinstance(value, (tuple, list)):
        return ",".join(str(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True, separators=(",", ":"))
    if isinstance(value, Path):
        return str(value)
    return value


def _clean_text(field_name: str, value: Any, *, allow_empty: bool) -> str:
    if not isinstance(value, str):
        raise ConfigError("validation_failed", f"{field_name} must be a string value.",
                          status_code=422, errors=[f"{field_name} must be text"])
    if _CONTROL_RE.search(value):
        raise ConfigError("validation_failed", f"{field_name} must be a single line without control characters.",
                          status_code=422, errors=["control characters and line breaks are not allowed"])
    text = value.strip()
    if "\n" in value or "\r" in value:
        raise ConfigError("validation_failed", f"{field_name} must be a single line.",
                          status_code=422, errors=["line breaks are not allowed"])
    if not text and not allow_empty:
        raise ConfigError("validation_failed", f"{field_name} is required and cannot be empty.",
                          status_code=422, errors=["value is required"])
    if len(text) > 512:
        raise ConfigError("validation_failed", f"{field_name} is too long (maximum 512 characters).",
                          status_code=422, errors=["maximum length is 512 characters"])
    return text


def _parse_float(field_name: str, value: Any, *, integer: bool) -> float | int:
    if isinstance(value, bool) or value is None:
        raise ConfigError("validation_failed", f"{field_name} must be a number.",
                          status_code=422, errors=["expected a number"])
    if integer:
        if isinstance(value, int):
            number: int | float = value
        elif isinstance(value, str):
            text = value.strip()
            if not re.fullmatch(r"[+-]?\d+", text):
                raise ConfigError("validation_failed", f"{field_name} must be a whole number.",
                                  status_code=422, errors=["expected a whole number"])
            number = int(text)
        else:
            raise ConfigError("validation_failed", f"{field_name} must be a whole number.",
                              status_code=422, errors=["expected a whole number"])
    else:
        if isinstance(value, (int, float)):
            number = float(value)
        elif isinstance(value, str):
            text = value.strip()
            if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", text):
                raise ConfigError("validation_failed", f"{field_name} must be a number.",
                                  status_code=422, errors=["expected a number"])
            number = float(text)
        else:
            raise ConfigError("validation_failed", f"{field_name} must be a number.",
                              status_code=422, errors=["expected a number"])
        if not math.isfinite(float(number)):
            raise ConfigError("validation_failed", f"{field_name} must be finite.",
                              status_code=422, errors=["must be finite"])
    return int(number) if integer else float(number)


def _resolve_project_path(raw: str, project_root: Path) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        path = project_root / path
    try:
        return path.resolve()
    except OSError:
        return path


def _normalize_cors(value: str) -> str:
    if not value:
        return ""
    origins: list[str] = []
    for item in value.split(","):
        origin = item.strip().rstrip("/")
        if not origin:
            continue
        if "*" in origin:
            raise ConfigError("validation_failed", "api_cors_origins cannot contain a wildcard.",
                              status_code=422, errors=["wildcard origins are not allowed"])
        parsed = urlsplit(origin)
        if (parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username
                or parsed.password or parsed.query or parsed.fragment
                or parsed.path not in {"", "/"}):
            raise ConfigError("validation_failed",
                              "api_cors_origins must contain only http(s) origins with a host.",
                              status_code=422,
                              errors=["each entry must be an http(s) origin without path, credentials or wildcard"])
        origins.append(f"{parsed.scheme}://{parsed.netloc}".lower())
    return ",".join(origins)


def _normalize_url(spec: SettingSpec, value: Any) -> tuple[str, str]:
    allow_empty = spec.field in _OPTIONAL_FIELDS
    text = _clean_text(spec.field, value, allow_empty=allow_empty)
    if not text:
        return "", ""
    if len(text) > 500:
        raise ConfigError("validation_failed", f"{spec.field} is too long.",
                          status_code=422, errors=["maximum URL length is 500 characters"])
    parsed = urlsplit(text)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower().strip(".")
    if scheme not in {"http", "https"} or not parsed.netloc or not host:
        raise ConfigError("validation_failed", f"{spec.field} must be an absolute http(s) URL.",
                          status_code=422, errors=["invalid URL"])
    if parsed.username or parsed.password:
        raise ConfigError("validation_failed", f"{spec.field} must not contain embedded credentials.",
                          status_code=422, errors=["credentials in URLs are not allowed"])
    if parsed.query or parsed.fragment:
        raise ConfigError("validation_failed", f"{spec.field} must be a URL without query or fragment.",
                          status_code=422, errors=["query strings and fragments are not allowed"])
    try:
        port = parsed.port
    except ValueError as exc:
        raise ConfigError("validation_failed", f"{spec.field} has an invalid port.",
                          status_code=422, errors=["invalid port"]) from exc
    path = (parsed.path or "").rstrip("/")
    if spec.field == "ollama_base_url":
        if host not in _LOOPBACK:
            raise ConfigError(
                "validation_failed", "ollama_base_url must point to a loopback host (127.0.0.1, localhost or ::1).",
                status_code=422, errors=["local LLM endpoints must use the local-service security policy"])
        if port is not None and not (1 <= port <= 65535):
            raise ConfigError("validation_failed", "ollama_base_url has an invalid port.",
                              status_code=422, errors=["invalid port"])
        if path:
            raise ConfigError("validation_failed", "ollama_base_url must be the local service root URL.",
                              status_code=422, errors=["a path component is not allowed for the local LLM endpoint"])
        if port is None:
            port = 11434
        host_part = f"[{host}]" if ":" in host else host
        return f"{scheme}://{host_part}:{port}", f"{scheme}://{host_part}:{port}"
    try:
        from legalresearch.providers.http import UnsafeURLError, validate_outbound_url

        validate_outbound_url(text)
    except UnsafeURLError as exc:
        raise ConfigError(
            "validation_failed",
            f"{spec.field} was refused by the provider URL security policy (https for remote hosts; private, loopback or metadata addresses are not allowed).",
            status_code=422, errors=["URL refused by provider URL security policy"]) from exc
    except Exception as exc:
        if isinstance(exc, ConfigError):
            raise
        raise ConfigError("validation_failed", f"{spec.field} could not be validated as a URL.",
                          status_code=422, errors=["invalid URL"]) from exc
    if spec.field == "zotero_base_url" and scheme == "http":
        if host not in _LOOPBACK or (port or 80) != 23119:
            raise ConfigError(
                "validation_failed",
                "zotero_base_url may use http only for the local desktop connector at 127.0.0.1:23119.",
                status_code=422, errors=["HTTP Zotero URL must be the local desktop endpoint"])
    base = f"{scheme}://{parsed.netloc.lower()}{path}"
    return base, base


def _normalize_path(spec: SettingSpec, value: Any, project_root: Path) -> tuple[str, str]:
    allow_empty = spec.field in _OPTIONAL_FIELDS
    text = _clean_text(spec.field, value, allow_empty=allow_empty)
    if not text:
        return "", ""
    if len(text) > 1000:
        raise ConfigError("validation_failed", f"{spec.field} is too long.",
                          status_code=422, errors=["maximum path length is 1000 characters"])
    raw_path = Path(text)
    if any(part == ".." for part in raw_path.parts):
        raise ConfigError("validation_failed", f"{spec.field} must not contain '..' traversal segments.",
                          status_code=422, errors=["path traversal is not allowed"])
    if any(ch in text for ch in '*?"<>|'):
        raise ConfigError("validation_failed", f"{spec.field} contains characters not allowed in a path.",
                          status_code=422, errors=["invalid path character"])
    resolved = _resolve_project_path(text, project_root)
    if resolved == Path(resolved.anchor):
        raise ConfigError("validation_failed", f"{spec.field} cannot be a filesystem root.",
                          status_code=422, errors=["filesystem root is not allowed"])
    canonical = os.path.normcase(str(resolved))
    stored = raw_path.as_posix()
    return stored, canonical


def _normalize_list(spec: SettingSpec, value: Any) -> tuple[str, tuple[str, ...]]:
    if isinstance(value, (list, tuple)):
        parts = [str(item) for item in value]
    elif isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            try:
                loaded = json.loads(text)
            except ValueError as exc:
                raise ConfigError("validation_failed", "allow_upload_extensions must be a comma-separated list.",
                                  status_code=422, errors=["invalid extension list"]) from exc
            if not isinstance(loaded, list):
                raise ConfigError("validation_failed", "allow_upload_extensions must be a list.",
                                  status_code=422, errors=["invalid extension list"])
            parts = [str(item) for item in loaded]
        else:
            parts = re.split(r"[,\s]+", text)
    else:
        raise ConfigError("validation_failed", "allow_upload_extensions must be a comma-separated list.",
                          status_code=422, errors=["invalid extension list"])
    clean: set[str] = set()
    for part in parts:
        token = part.strip().lower()
        if not token:
            continue
        if not token.startswith("."):
            token = "." + token
        if not _EXT_RE.fullmatch(token):
            raise ConfigError("validation_failed",
                              "allow_upload_extensions entries must be extensions like .pdf or .docx.",
                              status_code=422, errors=["invalid extension entry"])
        clean.add(token)
    if not clean:
        raise ConfigError("validation_failed", "allow_upload_extensions cannot be empty.",
                          status_code=422, errors=["at least one extension is required"])
    if len(clean) > 32:
        raise ConfigError("validation_failed", "allow_upload_extensions accepts at most 32 extensions.",
                          status_code=422, errors=["too many extensions"])
    canonical = tuple(sorted(clean))
    return ",".join(canonical), canonical


def _normalize_json(spec: SettingSpec, value: Any) -> tuple[str, dict[str, int]]:
    if isinstance(value, dict):
        loaded: Any = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            loaded = {}
        else:
            if len(text) > 5000:
                raise ConfigError("validation_failed", "request_min_interval_ms is too long.",
                                  status_code=422, errors=["maximum length is 5000 characters"])
            try:
                loaded = json.loads(text)
            except ValueError as exc:
                raise ConfigError("validation_failed",
                                  "request_min_interval_ms must be a valid JSON object.",
                                  status_code=422, errors=["invalid JSON"]) from exc
    else:
        raise ConfigError("validation_failed", "request_min_interval_ms must be a JSON object.",
                          status_code=422, errors=["expected a JSON object"])
    if not isinstance(loaded, dict):
        raise ConfigError("validation_failed", "request_min_interval_ms must be a JSON object.",
                          status_code=422, errors=["expected a JSON object"])
    allowed = {member.value for member in _provider_ids()}
    clean: dict[str, int] = {}
    for key, raw_value in loaded.items():
        if not isinstance(key, str) or key not in allowed:
            raise ConfigError("validation_failed",
                              "request_min_interval_ms contains an unknown provider id.",
                              status_code=422, errors=["unknown provider id"])
        if isinstance(raw_value, bool):
            raise ConfigError("validation_failed",
                              "request_min_interval_ms values must be whole milliseconds.",
                              status_code=422, errors=["expected a whole number of milliseconds"])
        if isinstance(raw_value, str) and re.fullmatch(r"\d+", raw_value.strip()):
            number = int(raw_value.strip())
        elif isinstance(raw_value, int):
            number = raw_value
        else:
            raise ConfigError("validation_failed",
                              "request_min_interval_ms values must be whole milliseconds.",
                              status_code=422, errors=["expected a whole number of milliseconds"])
        if not (0 <= number <= 600_000):
            raise ConfigError("validation_failed",
                              "request_min_interval_ms values must be between 0 and 600000.",
                              status_code=422, errors=["millisecond value out of range"])
        clean[key] = number
    canonical_text = json.dumps(clean, sort_keys=True, separators=(",", ":"))
    return canonical_text, clean


def _provider_ids() -> Any:
    from legalresearch.domain.enums import ProviderId

    return ProviderId


def _normalize(spec: SettingSpec, value: Any, *, project_root: Path | None = None) -> tuple[str, Any]:
    """Validate ``value`` and return ``(text_to_store, canonical_comparable_value)``.

    Error messages never include the submitted value, which matters most when the setting is a
    secret or a URL that could contain credentials.
    """
    root = project_root or PROJECT_ROOT
    kind = spec.validation["type"]
    if kind == "boolean":
        if isinstance(value, bool):
            flag = value
        elif isinstance(value, str):
            token = value.strip().lower()
            if token in _TRUE_WORDS:
                flag = True
            elif token in _FALSE_WORDS:
                flag = False
            else:
                raise ConfigError("validation_failed",
                                  f"{spec.field} accepts only supported boolean representations (true/false, 1/0, yes/no, on/off).",
                                  status_code=422, errors=["invalid boolean value"])
        else:
            raise ConfigError("validation_failed", f"{spec.field} must be a boolean value.",
                              status_code=422, errors=["expected a boolean"])
        return ("true" if flag else "false"), flag
    if kind in {"integer", "number"}:
        number = _parse_float(spec.field, value, integer=(kind == "integer"))
        low, high = spec.validation.get("min"), spec.validation.get("max")
        if low is not None and float(number) < float(low):
            raise ConfigError("validation_failed", f"{spec.field} must be at least {low}.",
                              status_code=422, errors=[f"minimum is {low}"])
        if high is not None and float(number) > float(high):
            raise ConfigError("validation_failed", f"{spec.field} must be at most {high}.",
                              status_code=422, errors=[f"maximum is {high}"])
        return str(number), number
    if kind == "enum":
        text = _clean_text(spec.field, value, allow_empty=False)
        choices = spec.validation.get("choices") or []
        normalized = text.upper() if spec.field == "log_level" else text.lower()
        if normalized not in choices:
            raise ConfigError("validation_failed",
                              f"{spec.field} must be one of: {', '.join(choices)}.",
                              status_code=422, errors=["value is not an allowed choice"])
        return normalized, normalized
    if kind == "url":
        return _normalize_url(spec, value)
    if kind == "path":
        return _normalize_path(spec, value, root)
    if kind == "list":
        return _normalize_list(spec, value)
    if kind == "json":
        return _normalize_json(spec, value)
    if kind == "secret":
        if not isinstance(value, str):
            raise ConfigError("validation_failed", f"{spec.field} must be a text secret.",
                              status_code=422, errors=["expected a text secret"])
        if any(ch.isspace() for ch in value):
            raise ConfigError("validation_failed",
                              f"{spec.field} must not contain whitespace.",
                              status_code=422, errors=["whitespace is not allowed in a secret"])
        if _CONTROL_RE.search(value):
            raise ConfigError("validation_failed",
                              f"{spec.field} must not contain control characters.",
                              status_code=422, errors=["control characters are not allowed"])
        if not value:
            raise ConfigError("validation_failed",
                              f"{spec.field} cannot be empty; use the clear action to remove a saved secret.",
                              status_code=422, errors=["empty value is not allowed"])
        if len(value) > 4096:
            raise ConfigError("validation_failed", f"{spec.field} is too long.",
                              status_code=422, errors=["maximum secret length is 4096 characters"])
        return value, value
    # plain string
    allow_empty = spec.field in _OPTIONAL_FIELDS
    text = _clean_text(spec.field, value, allow_empty=allow_empty)
    if spec.field == "currency":
        text = text.upper()
        if not re.fullmatch(r"[A-Z]{3}", text):
            raise ConfigError("validation_failed", "currency must be three uppercase letters.",
                              status_code=422, errors=["expected a three-letter currency code"])
    elif spec.field == "researcher_email":
        if text and not _EMAIL_RE.fullmatch(text):
            raise ConfigError("validation_failed", "researcher_email must be a valid email address.",
                              status_code=422, errors=["invalid email address"])
    elif spec.field == "zotero_library_id":
        if text and not _ZOTERO_LIBRARY_RE.fullmatch(text):
            raise ConfigError("validation_failed",
                              "zotero_library_id must be '@me', a numeric user ID, or a group key.",
                              status_code=422, errors=["invalid Zotero library id"])
    elif spec.field == "api_cors_origins":
        text = _normalize_cors(text)
    elif spec.field == "user_agent":
        if len(text) > 512:
            raise ConfigError("validation_failed", "user_agent is too long.",
                              status_code=422, errors=["maximum length is 512 characters"])
    if len(text) > 1000 and spec.field not in {"user_agent"}:
        raise ConfigError("validation_failed", f"{spec.field} is too long.",
                          status_code=422, errors=["maximum length is 1000 characters"])
    return text, text


def _canonical_active(spec: SettingSpec, value: Any, project_root: Path = PROJECT_ROOT) -> Any:
    kind = spec.validation["type"]
    if kind == "secret":
        return str(value or "")
    if kind == "boolean":
        return bool(value)
    if kind == "integer":
        return int(value)
    if kind == "number":
        return float(value)
    if kind == "path":
        text = str(value or "")
        if not text:
            return ""
        return os.path.normcase(str(_resolve_project_path(text, project_root)))
    if kind == "list":
        return tuple(sorted(str(item).lower() for item in (value or ())))
    if kind == "json":
        if isinstance(value, dict):
            return {str(k): int(v) for k, v in value.items()}
        try:
            loaded = json.loads(str(value or "{}"))
            return {str(k): int(v) for k, v in loaded.items()} if isinstance(loaded, dict) else {}
        except Exception:
            return {}
    return str(value if value is not None else "")


def _display_active(spec: SettingSpec, value: Any) -> Any:
    kind = spec.validation["type"]
    if kind == "boolean":
        return bool(value)
    if kind == "integer":
        return int(value)
    if kind == "number":
        return float(value)
    if kind == "list":
        return ",".join(str(item) for item in (value or ()))
    if kind == "json":
        if isinstance(value, dict):
            return json.dumps(value, sort_keys=True, separators=(",", ":"))
        return str(value or "{}")
    return str(value if value is not None else "")


# ---------------------------------------------------------------------- env file


@dataclass
class _EnvEntry:
    key: str
    value: str
    line_index: int
    prefix: str


@dataclass
class _EnvDocument:
    lines: list[str]
    newline: str
    trailing_newline: bool
    bom: bool
    entries: dict[str, list[_EnvEntry]] = field(default_factory=dict)


def _decode_quoted(raw: str, quote: str, line_number: int) -> tuple[str, str]:
    out: list[str] = []
    index = 1
    closed = False
    while index < len(raw):
        ch = raw[index]
        if quote == '"' and ch == "\\":
            index += 1
            if index >= len(raw):
                break
            escaped = raw[index]
            mapping = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"', "'": "'"}
            out.append(mapping.get(escaped, escaped))
            index += 1
            continue
        if ch == quote:
            closed = True
            index += 1
            break
        out.append(ch)
        index += 1
    if not closed:
        raise ConfigError("config_file_malformed",
                          f".env line {line_number} has an unterminated quoted value.",
                          status_code=409)
    rest = raw[index:].lstrip()
    if rest and not rest.startswith("#"):
        raise ConfigError("config_file_malformed",
                          f".env line {line_number} has unexpected characters after a quoted value.",
                          status_code=409)
    return "".join(out), raw[:index]


def _parse_assignment_value(raw: str, line_number: int) -> str:
    text = raw.strip()
    if not text:
        return ""
    if text[0] in {'"', "'"}:
        value, _ = _decode_quoted(raw.lstrip(), text[0], line_number)
        if "\x00" in value:
            raise ConfigError("config_file_malformed",
                              f".env line {line_number} contains a NUL character.", status_code=409)
        return value
    # Unquoted: a # preceded by whitespace starts a comment.
    cut = len(text)
    for index, ch in enumerate(text):
        if ch == "#" and (index == 0 or text[index - 1].isspace()):
            cut = index
            break
    value = text[:cut].rstrip()
    if "\x00" in value:
        raise ConfigError("config_file_malformed",
                          f".env line {line_number} contains a NUL character.", status_code=409)
    return value


def _parse_document(text: str) -> _EnvDocument:
    if "\x00" in text:
        raise ConfigError("config_file_malformed", "the .env file contains a NUL character.", status_code=409)
    bom = text.startswith("\ufeff")
    if bom:
        text = text[1:]
    newline = "\r\n" if "\r\n" in text else "\n"
    trailing = text.endswith(("\n", "\r"))
    lines = text.splitlines()
    doc = _EnvDocument(lines=lines, newline=newline, trailing_newline=trailing, bom=bom)
    for index, line in enumerate(lines):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _ASSIGN_RE.match(line)
        if not match:
            raise ConfigError("config_file_malformed",
                              f".env line {index + 1} is not a KEY=VALUE assignment or comment.",
                              status_code=409)
        key = match.group(2)
        raw = match.group(4)
        value = _parse_assignment_value(raw, index + 1)
        doc.entries.setdefault(key, []).append(
            _EnvEntry(key=key, value=value, line_index=index, prefix=match.group(1)))
    return doc


def _encode_value(value: str) -> str:
    if value == "":
        return ""
    if _URL_SAFE_RE.fullmatch(value) and not value[0].isspace() and not value[-1].isspace():
        return value
    escaped = (value.replace("\\", "\\\\").replace('"', '\\"')
               .replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t"))
    return f'"{escaped}"'


def _render_document(doc: _EnvDocument) -> str:
    body = doc.newline.join(doc.lines)
    if doc.lines and doc.trailing_newline:
        body += doc.newline
    if doc.bom:
        body = "\ufeff" + body
    return body


def _set_in_document(doc: _EnvDocument, key: str, value: str) -> None:
    encoded = f"{key}={_encode_value(value)}"
    occurrences = doc.entries.get(key, [])
    if occurrences:
        first = occurrences[0]
        doc.lines[first.line_index] = f"{first.prefix}{encoded}"
        for duplicate in sorted(occurrences[1:], key=lambda e: e.line_index, reverse=True):
            del doc.lines[duplicate.line_index]
    else:
        doc.lines.append(encoded)
        doc.trailing_newline = True
    if doc.lines and not doc.trailing_newline and occurrences:
        doc.trailing_newline = True


def _remove_from_document(doc: _EnvDocument, key: str) -> bool:
    occurrences = doc.entries.get(key, [])
    if not occurrences:
        return False
    for entry in sorted(occurrences, key=lambda e: e.line_index, reverse=True):
        del doc.lines[entry.line_index]
    return True


# -------------------------------------------------------------- path and file IO


def _is_link_or_reparse(path: Path) -> bool:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    if attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
        return True
    try:
        if path.is_junction():
            return True
    except (AttributeError, OSError):
        pass
    return False


def _validate_env_path(path: Path) -> Path:
    raw = Path(path)
    if ".." in raw.parts:
        raise ConfigError("invalid_config_path", "the configuration path must not contain '..'.", status_code=400)
    target = raw if raw.is_absolute() else (PROJECT_ROOT / raw)
    if target.name != ".env":
        raise ConfigError("invalid_config_path", "only the project's .env file is managed.", status_code=400)
    parent = target.parent
    if not parent.exists() or not parent.is_dir():
        raise ConfigError("invalid_config_path", "the configuration directory does not exist.", status_code=400)
    if _is_link_or_reparse(parent):
        raise ConfigError("unsafe_config_path",
                          "the configuration directory is a symlink or reparse point; refusing to follow it.",
                          status_code=400)
    if _is_link_or_reparse(target):
        raise ConfigError("unsafe_config_path",
                          "the configuration file is a symlink or reparse point; refusing to follow it.",
                          status_code=400)
    if target.exists():
        try:
            info = os.lstat(target)
        except OSError as exc:
            raise ConfigError("config_read_failed", "the configuration file could not be inspected.",
                              status_code=409) from exc
        if not stat.S_ISREG(info.st_mode):
            raise ConfigError("invalid_config_path", "the configuration path is not a regular file.", status_code=400)
    return target


def _copy_windows_dacl(source: Path, destination: Path) -> None:
    """Copy the existing file's DACL onto the replacement file before an atomic replace."""
    import ctypes
    from ctypes import wintypes

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    se_file_object = 1
    dacl_security_information = 0x00000004

    get_info = advapi32.GetNamedSecurityInfoW
    get_info.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    get_info.restype = wintypes.DWORD
    set_info = advapi32.SetNamedSecurityInfoW
    set_info.argtypes = [
        wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
    ]
    set_info.restype = wintypes.DWORD
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    owner = ctypes.c_void_p()
    group = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    sacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    error = get_info(str(source), se_file_object, dacl_security_information,
                     ctypes.byref(owner), ctypes.byref(group), ctypes.byref(dacl),
                     ctypes.byref(sacl), ctypes.byref(descriptor))
    if error != 0:
        raise OSError(error, "could not read the existing file's Windows ACL")
    try:
        error = set_info(str(destination), se_file_object, dacl_security_information,
                         None, None, dacl, None)
        if error != 0:
            raise OSError(error, "could not apply the existing file's Windows ACL")
    finally:
        if descriptor.value:
            kernel32.LocalFree(descriptor)


def _thread_lock_for(path: Path) -> threading.RLock:
    key = os.path.normcase(str(path))
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _THREAD_LOCKS[key] = lock
        return lock


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    """Serialize writers across threads and processes without ever holding a secret."""
    lock_file = path.with_name(path.name + ".lock")
    if _is_link_or_reparse(lock_file):
        raise ConfigError("unsafe_config_path",
                          "the configuration lock file is a symlink or reparse point; refusing to follow it.",
                          status_code=400)
    with _thread_lock_for(path):
        flags = os.O_RDWR | os.O_CREAT
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            fd = os.open(lock_file, flags, 0o600)
        except OSError as exc:
            raise ConfigError("config_locked", "the configuration lock could not be opened.",
                              status_code=409) from exc
        locked = False
        try:
            if os.name == "nt":
                import msvcrt

                if os.fstat(fd).st_size == 0:
                    os.write(fd, b"\0")
                deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
                while True:
                    try:
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        locked = True
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise ConfigError("config_locked",
                                              "another save is in progress; try again.",
                                              status_code=409)
                        time.sleep(0.05)
            else:
                import fcntl

                deadline = time.monotonic() + _LOCK_TIMEOUT_SECONDS
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        locked = True
                        break
                    except OSError:
                        if time.monotonic() >= deadline:
                            raise ConfigError("config_locked",
                                              "another save is in progress; try again.",
                                              status_code=409)
                        time.sleep(0.05)
            yield
        finally:
            if locked:
                try:
                    if os.name == "nt":
                        import msvcrt

                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
            try:
                os.close(fd)
            except OSError:
                pass


def _atomic_write(target: Path, text: str) -> None:
    existing_info: os.stat_result | None = None
    if target.exists():
        existing_info = os.lstat(target)
    payload = text.encode("utf-8")
    fd, temp_name = tempfile.mkstemp(dir=str(target.parent), prefix=".env.", suffix=".tmp")
    temp_path = Path(temp_name)
    replaced = False
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if existing_info is not None:
            if os.name == "nt":
                _copy_windows_dacl(target, temp_path)
            else:
                os.chmod(temp_path, stat.S_IMODE(existing_info.st_mode))
        else:
            if os.name != "nt":
                os.chmod(temp_path, 0o600)
        os.replace(temp_path, target)
        replaced = True
        if os.name != "nt":
            try:
                dir_fd = os.open(str(target.parent), os.O_RDONLY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                pass
    except OSError as exc:
        raise ConfigError("config_write_failed",
                          "the configuration file could not be written; the previous file was left unchanged.",
                          status_code=500) from exc
    finally:
        if not replaced:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass


# --------------------------------------------------------------------- manager


_STATUS_LABELS = {
    "applied": "Applied",
    "saved_restart_required": "Saved — restart required",
    "validation_failed": "Validation failed",
    "not_configured": "Not configured",
}


class EnvironmentConfigManager:
    """Allowlisted reader/writer for one discovered ``.env`` file."""

    def __init__(self, env_path: Path | None = None, project_root: Path | None = None):
        self.env_path = Path(env_path) if env_path is not None else env_file_path()
        self.project_root = Path(project_root) if project_root is not None else PROJECT_ROOT

    # ---------------------------------------------------------------- read side

    def _safe_target(self) -> Path:
        return _validate_env_path(self.env_path)

    def _read_document(self, target: Path) -> _EnvDocument | None:
        if not target.exists():
            return _EnvDocument(lines=[], newline="\n", trailing_newline=True, bom=False)
        try:
            raw = target.read_bytes()
        except OSError as exc:
            raise ConfigError("config_read_failed", "the configuration file could not be read.",
                              status_code=500) from exc
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ConfigError("config_file_malformed", "the .env file is not valid UTF-8.", status_code=409) from exc
        return _parse_document(text)

    def _view(self, spec: SettingSpec, settings: Settings, doc: _EnvDocument | None,
              file_error: str) -> dict[str, Any]:
        env_name = spec.env_name
        in_environment = env_name in os.environ
        env_raw = os.environ.get(env_name) if in_environment else None
        entries = doc.entries.get(env_name, []) if doc is not None else []
        in_dotenv = bool(entries)
        file_raw = entries[0].value if entries else None
        active_raw = getattr(settings, spec.field)
        active_canonical = _canonical_active(spec, active_raw, self.project_root)

        validation_errors: list[str] = []
        pending = False
        expected_canonical = spec.default_canonical
        if file_error:
            status = "validation_failed"
            validation_errors = [file_error]
        else:
            if in_environment:
                source_raw: str | None = env_raw
            elif in_dotenv:
                source_raw = file_raw
            else:
                source_raw = None
            expected_canonical = spec.default_canonical
            if source_raw is not None:
                if spec.secret and not source_raw.strip():
                    expected_canonical = ""
                else:
                    try:
                        _, expected_canonical = _normalize(
                            spec, source_raw, project_root=self.project_root)
                    except ConfigError as exc:
                        validation_errors = exc.errors or [exc.message]
            dotenv_differs_from_env = False
            if in_dotenv and in_environment and file_raw is not None:
                try:
                    if spec.secret and not file_raw.strip():
                        file_canonical = ""
                    else:
                        _, file_canonical = _normalize(
                            spec, file_raw, project_root=self.project_root)
                    dotenv_differs_from_env = file_canonical != expected_canonical
                except ConfigError as exc:
                    if not validation_errors:
                        validation_errors = exc.errors or [exc.message]
            if validation_errors:
                status = "validation_failed"
            elif spec.secret:
                configured = bool(active_canonical)
                expected_present = bool(expected_canonical)
                if not configured and not expected_present:
                    status = "not_configured"
                elif active_canonical == expected_canonical and not dotenv_differs_from_env:
                    status = "applied"
                else:
                    status = "saved_restart_required"
                    pending = True
            else:
                if active_canonical == expected_canonical and not dotenv_differs_from_env:
                    status = "applied"
                else:
                    status = "saved_restart_required"
                    pending = True

        if spec.secret:
            configured = bool(active_canonical) or bool(expected_canonical)
            if in_environment and (env_raw or ""):
                source = "environment"
            elif in_dotenv and (file_raw or ""):
                source = "dotenv"
            elif configured or expected_secret_present(spec, doc, env_raw, in_environment,
                                                       in_dotenv):
                source = "runtime"
            else:
                source = "not_configured"
        else:
            source = ("environment" if in_environment
                      else "dotenv" if in_dotenv else "default")

        result: dict[str, Any] = {
            "env_name": env_name,
            "field": spec.field,
            "group": spec.group,
            "label": spec.label,
            "description": spec.description,
            "input_type": spec.input_type,
            "secret": spec.secret,
            "required": spec.required,
            "default": spec.default,
            "validation": spec.validation,
            "restart_required": spec.restart_required,
            "configured": configured if spec.secret else bool(active_canonical),
            "source": source,
            "in_environment": in_environment,
            "in_dotenv": in_dotenv,
            "pending_restart": pending,
            "status": status,
            "status_label": _STATUS_LABELS[status],
            "validation_errors": validation_errors,
        }
        if spec.secret:
            result["secret_status"] = "configured" if result["configured"] else "missing"
        else:
            result["value"] = _display_active(spec, active_raw)
        return result

    def overview(self, settings: Settings) -> dict[str, Any]:
        target = self._safe_target()
        doc: _EnvDocument | None = None
        file_error = ""
        try:
            doc = self._read_document(target)
        except ConfigError as exc:
            file_error = exc.message
        groups: list[dict[str, Any]] = []
        pending_names: list[str] = []
        invalid_names: list[str] = []
        for group in GROUP_META:
            views: list[dict[str, Any]] = []
            for name in _GROUP_FIELDS[group["id"]]:
                view = self._view(_SCHEMA[name], settings, doc, file_error)
                views.append(view)
                if view["status"] == "saved_restart_required":
                    pending_names.append(view["env_name"])
                elif view["status"] == "validation_failed":
                    invalid_names.append(view["env_name"])
            groups.append({**group, "settings": views})
        return {
            "status": "ok",
            "config_file": ".env",
            "config_exists": target.exists(),
            "config_file_error": file_error,
            "groups": groups,
            "restart": {
                "required": bool(pending_names),
                "pending": pending_names,
                "message": (
                    "Saved changes are waiting for a restart of the application."
                    if pending_names else
                    "The running process matches the saved configuration."
                ),
            },
            "invalid": invalid_names,
            "policy": (
                "Saving writes only allowlisted variables to the project .env with atomic replacement, "
                "preserving comments and unrelated entries. Values are validated before writing. "
                "Secret values are never returned to the browser, logs or audit records. The process "
                "loads configuration at startup, so every saved change is reported as restart-required "
                "until the application is restarted."
            ),
            "secrets_policy": (
                "API keys, tokens and the API access key are write-only: the API reports configured or "
                "missing only, and clearing requires an explicit confirmation."
            ),
        }

    def schema_metadata(self) -> dict[str, Any]:
        target = self._safe_target()
        return {
            "status": "ok",
            "config_file": ".env",
            "config_exists": target.exists(),
            "groups": [
                {
                    **group,
                    "settings": [
                        {
                            "env_name": _SCHEMA[name].env_name,
                            "field": _SCHEMA[name].field,
                            "group": _SCHEMA[name].group,
                            "label": _SCHEMA[name].label,
                            "description": _SCHEMA[name].description,
                            "input_type": _SCHEMA[name].input_type,
                            "secret": _SCHEMA[name].secret,
                            "required": _SCHEMA[name].required,
                            "default": _SCHEMA[name].default,
                            "validation": _SCHEMA[name].validation,
                            "restart_required": _SCHEMA[name].restart_required,
                        }
                        for name in _GROUP_FIELDS[group["id"]]
                    ],
                }
                for group in GROUP_META
            ],
            "count": len(_SCHEMA),
        }

    def restart_status(self, settings: Settings) -> dict[str, Any]:
        overview = self.overview(settings)
        pending = list(overview["restart"]["pending"])
        invalid = list(overview["invalid"])
        return {
            "status": "ok",
            "restart_required": bool(pending),
            "pending": pending,
            "invalid": invalid,
            "message": overview["restart"]["message"],
            "note": (
                "The running process resolved its settings at startup. A setting appears in pending "
                "only when the saved configuration differs from what the process loaded."
            ),
        }

    # --------------------------------------------------------------- write side

    def _spec(self, env_name: str) -> SettingSpec:
        name = str(env_name or "").strip()
        if not name.startswith(ENV_PREFIX):
            raise ConfigError("unsupported_setting",
                              "only documented LRP_ variables are supported by this manager.",
                              status_code=400)
        field_name = name[len(ENV_PREFIX):].lower()
        spec = _SCHEMA.get(field_name)
        if spec is None or spec.env_name != name:
            raise ConfigError("unsupported_setting",
                              "that environment variable is not an editable setting.",
                              status_code=400)
        return spec

    def validate(self, env_name: str, value: Any) -> dict[str, Any]:
        spec = self._spec(env_name)
        try:
            _, canonical = _normalize(spec, value, project_root=self.project_root)
        except ConfigError as exc:
            return {
                "status": "validation_failed",
                "valid": False,
                "env_name": spec.env_name,
                "errors": exc.errors or [exc.message],
                "message": exc.message,
            }
        return {
            "status": "valid",
            "valid": True,
            "env_name": spec.env_name,
            "secret": spec.secret,
            "normalized": None if spec.secret else _display_from_canonical(spec, canonical),
            "errors": [],
            "message": "Value satisfies the setting's validation rules.",
        }

    def _mutation_result(self, action: str, spec: SettingSpec, settings: Settings) -> dict[str, Any]:
        target = self._safe_target()
        doc = self._read_document(target)
        view = self._view(spec, settings, doc, "")
        pending = bool(view["pending_restart"])
        if action == "clear" and view["source"] == "environment":
            message = ("Removed the .env override. The variable is still present in the process "
                       "environment, so the setting remains configured until that variable is removed "
                       "and the application is restarted.")
        elif pending and view["source"] == "environment":
            message = ("Saved to .env, but the process environment also sets this variable and takes "
                       "precedence. Remove the environment variable and restart the application to "
                       "apply the saved value.")
        elif pending:
            message = "Saved to .env. Restart the application to apply the change."
        else:
            message = "Saved. The running process already matches the saved value; no restart is needed."
        return {
            "status": "ok",
            "action": action,
            "saved": True,
            "cleared": action == "clear",
            "env_name": spec.env_name,
            "setting": view,
            "restart_required": pending,
            "status_label": view["status_label"],
            "message": message,
        }

    def update(self, env_name: str, value: Any, settings: Settings) -> dict[str, Any]:
        spec = self._spec(env_name)
        _, canonical = _normalize(spec, value, project_root=self.project_root)
        stored_text = canonical if isinstance(canonical, str) else _display_from_canonical(spec, canonical)
        if spec.validation["type"] == "list":
            stored_text = _display_from_canonical(spec, canonical)
        elif spec.validation["type"] == "json":
            stored_text = _display_from_canonical(spec, canonical)
        elif spec.validation["type"] == "path":
            stored_text = str(value).strip() if isinstance(value, str) else stored_text
            stored_text = stored_text.replace("\\", "/") if os.name == "nt" else stored_text
        elif spec.validation["type"] in {"integer", "number", "boolean", "enum"}:
            stored_text = _display_from_canonical(spec, canonical)
        target = self._safe_target()
        with _locked(target):
            doc = self._read_document(target)
            assert doc is not None
            replaced = bool(doc.entries.get(spec.env_name)) or bool(os.environ.get(spec.env_name))
            _set_in_document(doc, spec.env_name, stored_text)
            _atomic_write(target, _render_document(doc))
        result = self._mutation_result("update", spec, settings)
        result["replaced"] = replaced
        return result

    def clear(self, env_name: str, confirm: Any, settings: Settings) -> dict[str, Any]:
        spec = self._spec(env_name)
        if not isinstance(confirm, str) or confirm != spec.env_name:
            raise ConfigError(
                "confirmation_required",
                f"clearing a setting requires explicit confirmation with the variable name {spec.env_name}.",
                status_code=400,
            )
        target = self._safe_target()
        with _locked(target):
            doc = self._read_document(target)
            assert doc is not None
            if not _remove_from_document(doc, spec.env_name):
                if spec.env_name in os.environ:
                    raise ConfigError(
                        "managed_by_environment",
                        "this variable is set in the process environment and has no .env entry to clear; "
                        "remove it from the environment and restart the application.",
                        status_code=409,
                    )
                raise ConfigError(
                    "not_in_config_file",
                    "there is no saved .env entry for this setting to clear.",
                    status_code=409,
                )
            _atomic_write(target, _render_document(doc))
        return self._mutation_result("clear", spec, settings)


def expected_secret_present(spec: SettingSpec, doc: _EnvDocument | None, env_raw: str | None,
                            in_environment: bool, in_dotenv: bool) -> bool:
    if in_environment:
        return bool(env_raw)
    if in_dotenv and doc is not None:
        entries = doc.entries.get(spec.env_name, [])
        return bool(entries and entries[0].value)
    return False


def _display_from_canonical(spec: SettingSpec, canonical: Any) -> str:
    kind = spec.validation["type"]
    if kind == "boolean":
        return "true" if canonical else "false"
    if kind in {"integer"}:
        return str(int(canonical))
    if kind == "number":
        return str(float(canonical))
    if kind == "list":
        return ",".join(canonical)
    if kind == "json":
        return json.dumps(canonical, sort_keys=True, separators=(",", ":"))
    if kind == "path":
        return str(canonical)
    return str(canonical)


_SCHEMA: dict[str, SettingSpec] = _build_schema()

GROUPS: tuple[dict[str, str], ...] = GROUP_META


def setting_specs() -> dict[str, SettingSpec]:
    return dict(_SCHEMA)
