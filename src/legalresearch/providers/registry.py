"""Provider registry: the single place that knows which adapters exist.

Adding a source means writing one adapter module and adding it to `_ADAPTER_TYPES`.
Nothing else in the platform needs to know a provider exists.

Ordering matters for presentation and for the "first provider that answers" path in
the ingest layer, so it runs cheapest-and-broadest first and ends with the sources
that need researcher involvement:

  openalex, crossref, doaj, semantic_scholar, arxiv, internet_archive, ssrn
  then the legal sources from providers/legal: india_code, e_gazette, rbi, sebi, ibbi,
  mca, meity, supreme_court, high_court, eur_lex, sso_legislation, mas, courtlistener
  and last, zotero: the researcher's own library, off until explicitly configured

Every adapter here is `CostClass.FREE`, `CostClass.FREE_KEY_REQUIRED` or `CostClass.LOCAL`
(Zotero reads a library already on this machine); `paid_adapters` is deliberately absent. The
registry asserts that on import so a paid adapter cannot be added to this list by accident.
"""
from __future__ import annotations

from legalresearch.config import Settings, get_settings
from legalresearch.domain.enums import CostClass, ProviderId
from legalresearch.providers.arxiv import ArxivAdapter
from legalresearch.providers.base import ProviderAdapter
from legalresearch.providers.crossref import CrossrefAdapter
from legalresearch.providers.doaj import DoajAdapter
from legalresearch.providers.internet_archive import InternetArchiveAdapter
from legalresearch.providers.legal import LEGAL_ADAPTER_TYPES
from legalresearch.providers.openalex import OpenAlexAdapter
from legalresearch.providers.semantic_scholar import SemanticScholarAdapter
from legalresearch.providers.ssrn import SsrnAdapter
from legalresearch.providers.zotero import ZoteroAdapter

_ADAPTER_TYPES: tuple[type[ProviderAdapter], ...] = (
    OpenAlexAdapter,        # broadest free scholarly index, has a citation graph
    CrossrefAdapter,        # publisher-deposited DOIs and reference lists
    DoajAdapter,            # open-access-only, journal-level peer-review evidence
    SemanticScholarAdapter, # second citation graph, keyless at a low rate
    ArxivAdapter,           # preprints: physics, math, CS, q-bio/q-fin, stats, econ
    InternetArchiveAdapter, # open-access texts and grey literature
    SsrnAdapter,            # metadata-only: no public API, off unless flagged on
    # Official legal sources, in the order Indian legal research should try them: the statute
    # book, the Gazette, the regulators, the courts, then the foreign comparators. Each module
    # in providers/legal/ records what was verified live and what is a documented
    # METADATA_ONLY / BLOCKED degradation. All are CostClass.FREE — the guard below is what
    # stops a legal source from ever becoming a paywall.
    *LEGAL_ADAPTER_TYPES,
    # The researcher's own shelf, last and off by default. Not a discovery index: services/discovery.py
    # excludes it from the sweep so saved items are never counted as literature found on search.
    ZoteroAdapter,
)

_FREE_CLASSES = {CostClass.FREE, CostClass.FREE_KEY_REQUIRED, CostClass.LOCAL, CostClass.HUMAN}


def _resolve(settings: Settings | None) -> Settings:
    return settings if isinstance(settings, Settings) else get_settings()


def all_adapters(settings: Settings | None = None) -> list[ProviderAdapter]:
    """Fresh adapter instances bound to the given settings."""
    resolved = _resolve(settings)
    adapters = [cls(resolved) for cls in _ADAPTER_TYPES]
    offenders = [a.id for a in adapters if a.cost_class not in _FREE_CLASSES]
    if offenders:  # a discovery provider may never reach for the wallet by default
        raise RuntimeError(f"non-free scholarly adapters registered: {offenders}")
    return adapters


def get_adapter(provider_id: str, settings: Settings | None = None) -> ProviderAdapter | None:
    wanted = (provider_id or "").strip().lower().replace("-", "_")
    for adapter in all_adapters(settings):
        if adapter.id == wanted or adapter.label.lower() == wanted:
            return adapter
    return None


def enabled_adapters(settings: Settings | None = None,
                     capability: str | None = None) -> list[ProviderAdapter]:
    """Adapters that are switched on, reachable, and (optionally) do this job."""
    adapters = [a for a in all_adapters(settings) if a.is_enabled()]
    if capability:
        adapters = [a for a in adapters if a.supports(capability)]
    return adapters


def provider_status(settings: Settings | None = None) -> list[dict]:
    """One row per provider for the UI and the pre-run cost report."""
    resolved = _resolve(settings)
    rows: list[dict] = []
    for adapter in all_adapters(resolved):
        status = adapter.status()
        status["offline_mode"] = bool(getattr(resolved, "offline_mode", False))
        status["min_interval_ms"] = int(
            (getattr(resolved, "request_min_interval_ms", {}) or {}).get(adapter.id, 500))
        status["provider_id"] = _provider_id_value(adapter.id)
        rows.append(status)
    return rows


def _provider_id_value(adapter_id: str) -> str:
    for member in ProviderId:
        if member.value == adapter_id:
            return member.value
    return adapter_id
