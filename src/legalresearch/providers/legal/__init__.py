"""Legal source adapters — official statutes, notifications, regulator instruments, judgments.

``LEGAL_ADAPTER_TYPES`` is the list :mod:`legalresearch.providers.registry` appends to the scholarly
adapters. Order is the order the sources are worth trying in for Indian legal research: the
statute book first, then the Gazette, then the regulators, then the courts, then the foreign
comparators. Every entry here is ``CostClass.FREE``; the registry refuses to import a paid
adapter, and that guard is the reason a legal source can never quietly become a paywall.

Each adapter's own module docstring records what was verified against the live portal and what
is a documented degradation, so the honest limits of a source live with the source.
"""
from __future__ import annotations

from legalresearch.providers.legal.courtlistener import CourtListenerAdapter
from legalresearch.providers.legal.e_gazette import EGazetteAdapter
from legalresearch.providers.legal.eur_lex import EurLexAdapter
from legalresearch.providers.legal.high_court import HighCourtAdapter
from legalresearch.providers.legal.india_code import IndiaCodeAdapter
from legalresearch.providers.legal.regulators import (
    HtmlIndexAdapter, IbbiAdapter, MasAdapter, McaAdapter, MeityAdapter, RbiAdapter, SebiAdapter,
)
from legalresearch.providers.legal.sso_legislation import SsoLegislationAdapter
from legalresearch.providers.legal.supreme_court import SupremeCourtAdapter

#: Registered by providers/registry.py. The ids must match ``Settings.enable_<id>`` exactly:
#: india_code, e_gazette, rbi, sebi, ibbi, mca, meity, supreme_court, high_court, eur_lex,
#: sso_legislation, mas, courtlistener. ``legalresearch/legal/statutes.py::LEGAL_PROVIDER_IDS`` is
#: the consumer that resolves an adapter by id, so a rename here silently disables a source.
LEGAL_ADAPTER_TYPES: tuple[type, ...] = (
    IndiaCodeAdapter,
    EGazetteAdapter,
    RbiAdapter,
    SebiAdapter,
    IbbiAdapter,
    McaAdapter,
    MeityAdapter,
    SupremeCourtAdapter,
    HighCourtAdapter,
    EurLexAdapter,
    SsoLegislationAdapter,
    MasAdapter,
    CourtListenerAdapter,
)

__all__ = [
    "CourtListenerAdapter",
    "EGazetteAdapter",
    "EurLexAdapter",
    "HighCourtAdapter",
    "HtmlIndexAdapter",
    "IbbiAdapter",
    "IndiaCodeAdapter",
    "LEGAL_ADAPTER_TYPES",
    "MasAdapter",
    "McaAdapter",
    "MeityAdapter",
    "RbiAdapter",
    "SebiAdapter",
    "SsoLegislationAdapter",
    "SupremeCourtAdapter",
]
