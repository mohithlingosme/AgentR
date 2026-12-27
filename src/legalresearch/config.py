"""Runtime configuration. Secrets come only from the environment, never from code.

Every paid-capable provider is disabled here by default; turning one on requires
both an environment switch and an explicit per-project approval record.
"""
from __future__ import annotations

import json
import os
import re
import sys
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from dotenv import load_dotenv
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
APP_TITLE = "LexResearch AI"


def app_home_dir() -> Path:
    """Writable per-user home used by the frozen desktop build."""
    override = (os.environ.get("LRP_HOME") or "").strip()
    if override:
        return Path(override).expanduser()
    base = Path((os.environ.get("LOCALAPPDATA") or "").strip() or Path.home())
    return base / APP_TITLE


def env_file_path() -> Path:
    """The ``.env`` file the running application reads and the settings manager writes."""
    if getattr(sys, "frozen", False):
        return app_home_dir() / ".env"
    return PROJECT_ROOT / ".env"


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        # legacy .env keys from the earlier budget-mode script are honoured
        load_dotenv(env_file_path(), override=False)
        value = os.getenv(name)
    return (value or default).strip()


_TRUTHY = {"1", "true", "yes", "on"}


def env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name)
    if raw == "":
        return default
    return raw.lower() in _TRUTHY


class Settings(BaseSettings):
    # Every setting is addressed as LRP_<NAME> in the environment or .env file. A prefix is
    # deliberate: unprefixed names such as DEBUG or ENVIRONMENT collide with unrelated
    # variables that are commonly present in a shell.
    model_config = SettingsConfigDict(
        env_file=(env_file_path()),
        env_file_encoding="utf-8",
        env_prefix="LRP_",
        extra="ignore",
        case_sensitive=False,
        populate_by_name=True,
    )

    app_name: str = "LexResearch AI"
    environment: Literal["development", "staging", "production"] = "development"
    debug: bool = False

    # ------------------------------------------------------------------ paths
    data_dir: Path = Field(default=PROJECT_ROOT / "data")
    database_path: Path = Field(default=PROJECT_ROOT / "data" / "legalresearch.sqlite3")
    upload_dir: Path = Field(default=PROJECT_ROOT / "data" / "uploads")
    cache_dir: Path = Field(default=PROJECT_ROOT / "data" / "http_cache")
    output_dir: Path = Field(default=PROJECT_ROOT / "outputs")
    log_dir: Path = Field(default=PROJECT_ROOT / "logs")
    export_dir: Path = Field(default=PROJECT_ROOT / "outputs" / "exports")

    # ------------------------------------------------------------------ money
    currency: str = "INR"
    # NOTE (DEC-006 / DISC-011): the compiled fallback is 200 INR while .env.example sets
    # LRP_DEFAULT_PROJECT_BUDGET_INR=500. The authoritative ceiling is a product-owner
    # decision still pending; nothing here widens a budget automatically.
    default_project_budget_inr: float = 200.0
    default_paid_api_budget_inr: float = 0.0
    allow_paid_apis: bool = False
    require_approval_for_any_paid_call: bool = True
    # Per-request ceiling for anything that could ever be billed.
    max_single_paid_call_inr: float = 0.0
    # Optional extra money ceilings. Zero leaves the limit unset: the project ceiling and
    # the zero paid-API default still apply. The owner sets these (DEC-006).
    max_run_spend_inr: float = 0.0
    global_spend_ceiling_inr: float = 0.0
    spend_warning_threshold: float = 0.8

    # ---------------------------------------------------------------- network
    http_timeout_seconds: int = 40
    http_max_retries: int = 4
    http_backoff_base_seconds: float = 1.5
    user_agent: str = "LexResearch/1.0 (academic legal research; contact configured in .env)"
    respect_robots_txt: bool = True
    offline_mode: bool = False
    http_cache_ttl_seconds: int = 60 * 60 * 24 * 14
    http_cache_max_mb: int = 512
    request_min_interval_ms: dict[str, int] = Field(
        default_factory=lambda: {
            "openalex": 120,
            "crossref": 500,
            "doaj": 300,
            "semantic_scholar": 1200,
            "arxiv": 3000,
            "india_code": 1500,
            "e_gazette": 1500,
            "rbi": 1500,
            "sebi": 1500,
            "ibbi": 1500,
            "mca": 1500,
            "meity": 1500,
            "supreme_court": 2000,
            "courtlistener": 1200,
            "eur_lex": 1500,
            "sso_legislation": 1500,
            "mas": 1500,
        }
    )
    max_requests_per_run: int = 400
    #: How many providers discovery may query at once. Each provider still runs its queries
    #: sequentially so its own pacing is preserved; the fan-out is across providers, not queries.
    discovery_workers: int = 4

    # -------------------------------------------------- scholarly providers
    researcher_email: str = ""
    openalex_api_key: str = ""
    crossref_polite: bool = True
    doaj_api_key: str = ""
    semantic_scholar_api_key: str = ""
    enable_openalex: bool = True
    enable_crossref: bool = True
    enable_doaj: bool = True
    enable_semantic_scholar: bool = True
    enable_arxiv: bool = True
    enable_ssrn: bool = True
    enable_internet_archive: bool = True
    enable_courtlistener: bool = False
    courtlistener_api_token: str = ""
    enable_consensus: bool = False
    consensus_api_key: str = ""
    enable_zotero: bool = False
    zotero_api_key: str = ""
    zotero_library_id: str = ""
    # Empty means the Web API (api.zotero.org). Point it at http://127.0.0.1:23119 to read the
    # desktop app's local library instead, which needs no key but does need the app running.
    zotero_base_url: str = ""

    # ----------------------------------------------------- legal (India + EU)
    enable_india_code: bool = True
    enable_e_gazette: bool = True
    enable_rbi: bool = True
    enable_sebi: bool = True
    enable_ibbi: bool = True
    enable_mca: bool = True
    enable_meity: bool = True
    enable_supreme_court: bool = True
    enable_high_court: bool = True
    #: Which court portal a call means when the query names none. Only "delhi" has a listing
    #: path verified from this network; see providers/legal/high_court.py.
    high_court_default: str = "delhi"
    enable_eur_lex: bool = True
    enable_sso_legislation: bool = True
    enable_mas: bool = True

    # -------------------------------------------------------------------- llm
    llm_backend: Literal["none", "ollama", "openai_compatible"] = "none"
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b-instruct"
    ollama_timeout_seconds: int = 300
    openai_compatible_base_url: str = ""
    openai_compatible_api_key: str = ""
    openai_compatible_model: str = ""
    #: The operator asserts this hosted endpoint sits on a no-cost free tier. Without it a hosted
    #: call is OPTIONAL_PAID and the cost controller refuses it while paid APIs are disabled. The
    #: platform cannot verify a provider's billing; a quota/overage error is logged, never charged
    #: silently. Leave false for any endpoint that can bill you.
    openai_compatible_free_tier: bool = False
    llm_max_output_tokens: int = 1400
    llm_temperature: float = 0.2
    allow_manuscript_text_to_external_llm: bool = False
    #: Separate switch for confidential source material (as distinct from manuscript text). Both
    #: default off; turning one on still requires a scope-specific APPROVED gate for the destination.
    allow_confidential_source_to_external_llm: bool = False

    # ----------------------------------------------------------- orchestration
    enable_scheduler: bool = False
    #: The API process hosts one queue worker so a queued request runs without a second command.
    #: Set false to keep the server read/write-only and run ``legalresearch worker`` yourself.
    run_worker_in_process: bool = True
    #: How many queue-worker threads this process runs. Each one claims its own lease, so more
    #: threads mean more concurrent leases across projects; inside one project the engine's
    #: per-project lock still serialises handlers, because a step writes the shared pipeline mirror.
    #: Bounded above by the manifest's own pool ceilings, which ``claim`` enforces at claim time.
    task_worker_threads: int = 4
    task_max_attempts: int = 3
    checkpoint_keep_versions: int = 5
    auto_run_llm_tasks: bool = True

    # --------------------------------------------------------------- operations
    backup_dir: Path = Field(default=PROJECT_ROOT / "data" / "backups")
    #: How many successful scheduled/manual backups to keep. 0 disables pruning.
    backup_retention: int = 10
    #: Uploaded sources are user data; keep them in the bundle unless told otherwise.
    backup_include_uploads: bool = True
    log_level: str = "INFO"
    log_max_bytes: int = 5 * 1024 * 1024
    log_backup_count: int = 5
    #: A cache file untouched for this long may be removed by the cleanup job. Zero disables it.
    cache_cleanup_days: int = 30
    diagnostics_keep_reports: int = 10

    # ---------------------------------------------------------------- security
    upload_max_mb: int = 60
    # `NoDecode` matters: without it pydantic-settings JSON-decodes this tuple straight out of the
    # dotenv source and raises before any validator of mine can run, so a plain comma-separated
    # LRP_ALLOW_UPLOAD_EXTENSIONS in `.env` would be a startup crash instead of a setting.
    allow_upload_extensions: Annotated[tuple[str, ...], NoDecode] = (
        ".pdf", ".docx", ".txt", ".csv", ".ris", ".bib")
    #: PDF/DOCX extraction runs in a child process killed after this budget; limits bound
    #: pathological documents before they can exhaust the application.
    extraction_time_limit_seconds: float = 30.0
    extraction_kill_grace_seconds: float = 2.0
    extraction_isolate: bool = True
    extraction_max_pdf_pages: int = 2000
    extraction_max_pdf_objects: int = 200000
    extraction_max_docx_blocks: int = 20000
    extraction_max_text_chars: int = 25_000_000
    audit_log_retention_days: int = 3650
    api_require_key: bool = False
    api_access_key: str = ""
    #: Canonical local operator allowed to sign human-only decisions. Empty keeps the
    #: single-workstation behaviour (any named, non-machine human is accepted); when set, a
    #: human claim from any other name is treated as an unauthenticated machine claim.
    operator_name: str = ""

    # ------------------------------------------------------- the built web client
    # Empty keeps this a pure JSON service, which is what the tests and any non-browser client
    # expect. Point it at the Vite output (``frontend/dist``) to serve the SPA from this process.
    web_dir: str = ""
    # Comma-separated origins. Cross-origin access is a workstation opt-in, never a default.
    api_cors_origins: str = ""

    # ------------------------------------------------------------------- misc
    default_jurisdiction: str = "India"

    @field_validator("allow_upload_extensions", mode="before")
    @classmethod
    def _split_extensions(cls, value: object) -> object:
        """Accept a comma-separated list, a JSON list, or bare words; keep one canonical shape.

        A leading dot is added when missing, because ``Path.suffix`` always carries one, so a list
        of bare words would silently reject every upload. Sorted so the set cannot arrive in a
        different order on each run through PYTHONHASHSEED.
        """
        parts: list[str]
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                try:
                    parts = [str(p) for p in json.loads(text)]
                except ValueError:
                    parts = re.split(r"[,\s]+", text)
            else:
                parts = re.split(r"[,\s]+", text)
        elif isinstance(value, (list, tuple, set, frozenset)):
            parts = [str(p) for p in value]
        else:
            return value
        clean = sorted({(p.strip().lower() if p.strip().startswith(".")
                         else f".{p.strip().lower()}") for p in parts if p.strip()})
        return tuple(clean)

    @field_validator("database_path", "upload_dir", "cache_dir", "output_dir", "data_dir", "log_dir", "export_dir", "backup_dir")
    @classmethod
    def _absolute(cls, v: Path) -> Path:
        p = Path(v)
        return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()

    @property
    def database_url(self) -> str:
        return f"sqlite:///{self.database_path.as_posix()}"

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.database_path.parent, self.upload_dir, self.cache_dir,
                     self.output_dir, self.log_dir, self.export_dir, self.backup_dir):
            path.mkdir(parents=True, exist_ok=True)

    def public_dict(self) -> dict:
        """Settings with every secret masked — safe for logs and the UI."""
        credential_parts = ("api_key", "access_key", "token", "secret", "password",
                            "passwd", "credential", "authorization", "private_key")
        out: dict = {}
        for key, value in self.model_dump().items():
            lowered = key.lower()
            if any(tok in lowered for tok in credential_parts):
                if isinstance(value, bool):
                    out[key] = value
                else:
                    out[key] = "***configured***" if value else ""
            elif isinstance(value, Path):
                out[key] = str(value)
            else:
                out[key] = value
        return out

    def paid_providers_enabled(self) -> list[str]:
        # No paid adapter exists in this release. The switch stays so the cost guard has a
        # place to read from; it must not advertise a provider that cannot be called.
        return []


#: Hosts that reach only this machine. An empty host means "the default", which is loopback.
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", ""})
DEFAULT_BIND_HOST = "127.0.0.1"


class BindRefused(RuntimeError):
    """A non-loopback bind was requested without the API key that would guard it."""


def effective_bind(host: str | None, settings: Settings) -> str:
    """The address the API may listen on, or ``BindRefused``.

    One policy for the CLI, the desktop launcher and the app factory: loopback is the default
    and the only unguarded option. Every gate, approval and evidence record is reachable through
    this socket, so a LAN bind must be a deliberate setting plus a token, never a typo away.
    """
    chosen = str(host or "").strip()
    if chosen in LOOPBACK_HOSTS:
        return DEFAULT_BIND_HOST
    if not settings.api_require_key or not str(settings.api_access_key or "").strip():
        raise BindRefused(
            f"refusing to bind {chosen}: this is a local research workspace. "
            "Bind 127.0.0.1, or set LRP_API_REQUIRE_KEY=true and LRP_API_ACCESS_KEY first."
        )
    return chosen


#: The settings object the running process was handed, if any. See ``activate_settings``.
_ACTIVE: Settings | None = None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    if _ACTIVE is not None:   # see ``activate_settings``
        return _ACTIVE
    settings = Settings()
    # Unprefixed variables that the earlier budget-mode script already used, and that a
    # returning user may still have in .env, are bridged in here rather than silently ignored.
    if not os.getenv("LRP_OFFLINE_MODE") and env_bool("OFFLINE_MODE", False):
        settings.offline_mode = True
    if not os.getenv("LRP_LLM_BACKEND"):
        backend = _env("LLM_BACKEND")
        if backend in ("none", "ollama", "openai_compatible"):
            settings.llm_backend = backend
    if not os.getenv("LRP_ALLOW_PAID_APIS") and os.getenv("ALLOW_PAID_APIS") is not None:
        settings.allow_paid_apis = env_bool("ALLOW_PAID_APIS", False)
    if not os.getenv("LRP_OLLAMA_MODEL") and _env("OLLAMA_MODEL"):
        settings.ollama_model = _env("OLLAMA_MODEL")
    if not os.getenv("LRP_OLLAMA_BASE_URL") and _env("OLLAMA_BASE_URL"):
        settings.ollama_base_url = _env("OLLAMA_BASE_URL").rstrip("/")
    # Legacy .env keys used by the earlier budget-mode script.
    if not settings.consensus_api_key:
        settings.consensus_api_key = _env("CONSENSUS_API_KEY")
    if not settings.openalex_api_key:
        settings.openalex_api_key = _env("OPENALEX_API_KEY")
    if not settings.researcher_email:
        settings.researcher_email = _env("RESEARCHER_EMAIL")
    if not env_bool("ALLOW_CONSENSUS_API", False):
        settings.enable_consensus = False
    legacy_db = _env("DATABASE_PATH")
    if legacy_db and not os.getenv("LRP_DATABASE_PATH"):
        p = Path(legacy_db)
        settings.database_path = p if p.is_absolute() else (PROJECT_ROOT / p).resolve()
    legacy_out = _env("OUTPUT_DIR")
    if legacy_out and not os.getenv("LRP_OUTPUT_DIR"):
        p = Path(legacy_out)
        settings.output_dir = p if p.is_absolute() else (PROJECT_ROOT / p).resolve()
        settings.export_dir = settings.output_dir / "exports"
    settings.ensure_dirs()
    return settings


def activate_settings(settings: Settings | None) -> Settings | None:
    """Install one settings object as the process-wide default; return what it replaced.

    Http gateways, the cost controller and the LLM gateway are constructed deep inside a service
    call, which drops the caller's object on the way. Left to themselves they read the environment,
    so an app built with ``offline_mode=True`` could still place a request. The API app activates
    its settings for the life of its lifespan; pass ``None`` to go back to environment defaults.
    """
    global _ACTIVE
    previous = _ACTIVE
    _ACTIVE = settings
    get_settings.cache_clear()
    return previous


def reload_settings() -> Settings:
    get_settings.cache_clear()
    return get_settings()
