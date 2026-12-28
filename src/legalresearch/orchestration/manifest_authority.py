"""What a manifest *asks for* against what this build can actually do.

A task manifest names tools and roles as if they were granted. They are not. Authority in this
product is code -- ``llm/agents/privilege.py``, ``AGENT_SCOPE``, ``human_signature()`` -- and a
document cannot widen it (``docs/MANIFEST_ORCHESTRATION.md`` group L, conflict 3). This module is the
resolver that turns each request into one of exactly four answers, with the file that proves it:

``available``     a real adapter or local service performs it in this process right now;
``gated``         it exists, but consent, a key, budget or a named human stands in front of it;
``unavailable``   no implementation exists -- a refusal with a ``policy_decision``, never a result;
``deterministic`` no model persona is involved; a service performs the work.

Two honesty rules hold the whole module together. A capability may only be listed here because the
file:line beside it was read and does the work; and the resolver may only *narrow* a request --
``resolve_tools`` returns statuses, it never invents a tool that the manifest asked for.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any

from legalresearch.domain.enums import ProviderId

#: The three answers a tool request can get, plus the non-request case.
TOOL_OUTCOMES: tuple[str, ...] = ("available", "gated", "unavailable")


@dataclass(frozen=True)
class ToolCapability:
    """One requested capability, and the code that either implements it or does not."""

    tool: str
    kind: str
    backing: str
    outcome: str
    provider_ids: tuple[str, ...] = ()
    gate: str = ""
    note: str = ""

    def view(self, settings: Any = None) -> dict[str, Any]:
        status = self.outcome
        note = self.note
        if status == "available" and self.provider_ids and settings is not None:
            live = _enabled_provider_ids(settings)
            missing = [p for p in self.provider_ids if p not in live]
            if missing:
                status = "gated"
                note = (f"adapter(s) {', '.join(missing)} are not enabled in this environment; "
                        f"{self.gate or 'no calls are made on their behalf'}")
        return {"tool": self.tool, "kind": self.kind, "status": status,
                "backing": self.backing, "provider_ids": list(self.provider_ids),
                "gate": self.gate, "note": note or self.gate}


def _enabled_provider_ids(settings: Any) -> set[str]:
    from legalresearch.providers.registry import provider_status

    return {str(row.get("provider_id")) for row in provider_status(settings) if row.get("enabled")}


# ------------------------------------------------------------------ the 33 requested capabilities

#: Built from the Phase-0 audit (`docs/MANIFEST_ORCHESTRATION.md` group L), one row per name in the
#: manifest's ``permitted_tools``, each pointing at the implementation that was read. Three names have
#: no implementation at all; they stay here as `unavailable` so the refusal is traceable instead of
#: turning the request into a silent no-op or an invented result.
def _capabilities() -> tuple[ToolCapability, ...]:
    svc = "service"
    return (
        ToolCapability("academic_search", svc, "services/discovery.py:run_discovery", "gated",
                       ("openalex", "crossref", "semantic_scholar", "doaj"),
                       gate="fans out over enabled free adapters only; inert offline",
                       note="free adapters only -- no paid call is made for a research task"),
        ToolCapability("academic_search_preview", svc, "orchestration/handlers.py:_pilot_search",
                       "gated", ("openalex", "crossref"),
                       gate="two queries, commit=False; needs an enabled adapter"),
        ToolCapability("authorised_legal_database_search", "vendor_database",
                       "research_tools/registry.py:_specs (manupatra, scc_online, westlaw, "
                       "lexisnexis, heinonline)", "unavailable",
                       note="every institutional database is recorded with supports=frozenset() and "
                            "USER_ACTION_REQUIRED: no login, no scraping, only the researcher's own "
                            "export or upload is accepted"),
        ToolCapability("authority_status_lookup", svc, "legal/asof.py:derive_in_force_state",
                       "available", note="as-of status derived from stored snapshots"),
        ToolCapability("citation_graph_search", svc, "graph/citations.py:build_network", "available"),
        ToolCapability("citation_resolve", svc, "citation/verify.py:verify_citation", "available"),
        ToolCapability("claim_map_read", svc, "api/routes/evidence.py:claims / "
                       "orchestration/handlers.py:_argument_map", "available"),
        ToolCapability("crossref_search", "adapter", "providers/crossref.py:CrossrefAdapter.search",
                       "available", ("crossref",),
                       gate="network call; disappears under LRP_OFFLINE_MODE"),
        ToolCapability("deduplicate_by_identifier", svc, "services/ingest.py:find_existing_source",
                       "gated", gate="detection is automatic, the merge is a human action "
                                      "(api/routes/library.py)",
                       note="near-duplicates are reported, never silently merged"),
        ToolCapability("doaj_lookup", "adapter", "providers/doaj.py:DoajAdapter", "available",
                       ("doaj",), gate="network call; disappears under LRP_OFFLINE_MODE"),
        ToolCapability("document_extract", svc, "services/documents.py:ingest_file", "available"),
        ToolCapability("document_read", svc, "services/documents.py:get_text", "available"),
        ToolCapability("evidence_ledger_read", svc, "evidence/ledger.py:ledger_rows", "available"),
        ToolCapability("evidence_ledger_write_draft", svc, "evidence/ledger.py:create_claim",
                       "gated", gate="drafts only -- a verification verdict raises "
                                     "VerificationDenied for any non-human actor",
                       note="an agent may propose a claim, never confirm one"),
        ToolCapability("gap_assessment_write", svc, "ui/tab_gaps.py / api/routes/questions.py",
                       "gated", gate="the status change requires a named human; an automated actor "
                                     "gets 403 human_actor_required"),
        ToolCapability("journal_fit_assessment", svc, "journals/discovery.py:match_to_manuscript",
                       "available"),
        ToolCapability("journal_metadata_lookup", svc, "journals/issn.py:issn_lookup_corroborating",
                       "available", ("crossref", "doaj"),
                       gate="corroboration needs a reachable metadata provider"),
        ToolCapability("manuscript_diff", "none", "no implementation", "unavailable",
                       note="no version-to-version text diff exists in this build; only case-name "
                            "similarity and a stored field-level profile comparison"),
        ToolCapability("manuscript_version_create", svc, "llm/agents/writing.py:_persist",
                       "available"),
        ToolCapability("metadata_normalise", svc, "domain/normalise.py / providers/base.py:make_record",
                       "available"),
        ToolCapability("official_court_search", "adapter", "providers/legal/courtlistener.py",
                       "available", ("courtlistener",),
                       gate="token-required and off by default; legal/cases.py reads captured pages"),
        ToolCapability("official_journal_guidelines_lookup", svc,
                       "journals/legitimacy.py:check_author_guidelines", "available",
                       gate="reads a stored snapshot; a fresh fetch is a network call"),
        ToolCapability("official_legislation_search", svc, "legal/statutes.py:discover", "available",
                       ("india_code", "e_gazette", "eur_lex", "sso_legislation"),
                       gate="only the adapters enabled in this environment are queried"),
        ToolCapability("openalex_search", "adapter", "providers/openalex.py:OpenAlexAdapter.search",
                       "available", ("openalex",),
                       gate="network call; disappears under LRP_OFFLINE_MODE"),
        ToolCapability("outline_artifact_write", svc, "manuscript/assembly.py / "
                       "db/models_output.py:ManuscriptVersion.outline", "available"),
        ToolCapability("quality_audit_run", svc, "citation/checks.py:check_manuscript", "available",
                       note="produces an IntegrityReport; it does not certify anything"),
        ToolCapability("regulator_search", "adapter", "providers/legal/regulators.py:HtmlIndexAdapter",
                       "available", ("rbi", "sebi", "ibbi", "mca", "meity", "mas"),
                       gate="several regulator indexes are recorded as blocked or unverified; "
                            "manual capture stays the documented route"),
        ToolCapability("semantic_scholar_search", "adapter",
                       "providers/semantic_scholar.py:SemanticScholarAdapter.search", "available",
                       ("semantic_scholar",), gate="network call; disappears under LRP_OFFLINE_MODE"),
        ToolCapability("source_catalog_lookup", svc, "services/ingest.py:library_stats", "available"),
        ToolCapability("source_locator_read", svc, "extraction/chunking.py:find_locators",
                       "available"),
        ToolCapability("submission_package_generate", svc,
                       "journals/shortlist.py:prepare_submission_package", "gated",
                       gate="assembles files locally and never submits, emails or pays",
                       note="A07-submit stays a human gate with no automated path"),
        ToolCapability("thesis_repository_search", "none", "no implementation", "unavailable",
                       note="arXiv holds preprints, and providers/ssrn.py declares no capabilities; "
                            "no thesis or dissertation adapter exists"),
        ToolCapability("venue_risk_assessment", svc, "journals/legitimacy.py:assess_legitimacy",
                       "gated",
                       gate="a machine may reach PARTIALLY_VERIFIED, UNVERIFIED or QUESTIONABLE "
                            "only; VERIFIED_LEGITIMATE and REJECTED are human verdicts and an "
                            "automated caller pushed toward one gets PermissionError",
                       note="the live ISSN/indexing/APC/board checks run only when an http gateway is "
                            "passed in; otherwise the aggregation reads stored snapshots"),
    )


TOOL_CAPABILITIES: dict[str, ToolCapability] = {c.tool: c for c in _capabilities()}


def undeclared_providers() -> list[str]:
    """Capability rows naming a provider outside the declared ``ProviderId`` vocabulary.

    The same rule ``tests/test_truthful_claims.py`` applies to the provider screen: a table that
    advertises an adapter the platform never declared is marketing, not capability.
    """
    declared = {p.value for p in ProviderId}
    return sorted({pid for cap in TOOL_CAPABILITIES.values()
                   for pid in cap.provider_ids if pid not in declared})


def resolve_tools(names: Any, settings: Any = None) -> list[dict[str, Any]]:
    """Status for each requested capability, narrowing only. An unknown name is not silently dropped."""
    out: list[dict[str, Any]] = []
    for name in sorted({str(n) for n in names or ()}):
        cap = TOOL_CAPABILITIES.get(name)
        if cap is None:
            out.append({"tool": name, "kind": "unrecorded", "status": "unavailable",
                        "backing": "no audit entry for this capability name",
                        "provider_ids": [], "gate": "",
                        "note": "the manifest requests a capability this build has never been "
                                "audited against; it is refused rather than approximated"})
            continue
        out.append(cap.view(settings))
    return out


# ------------------------------------------------------------------ roles, and what runs them

#: The manifest's 19 role names, each resolved against ``llm/agents/__init__.py:AGENT_CLASSES`` (12
#: registered agents) or against the deterministic step that actually does the work. Many manifest
#: names collapse onto one agent; that collapse is stated here rather than hidden behind a lookup that
#: always finds something.
@dataclass(frozen=True)
class RoleResolution:
    role: str
    agent: str
    kind: str  # "agent" | "deterministic" | "unavailable"
    evidence: str
    note: str = ""

    def view(self) -> dict[str, Any]:
        return {"role": self.role, "agent": self.agent, "kind": self.kind,
                "available": self.kind != "unavailable", "evidence": self.evidence,
                "note": self.note or self.evidence}


def _roles() -> tuple[RoleResolution, ...]:
    return (
        RoleResolution("literature_research", "academic_literature", "agent",
                       "workflow step S26-synthesis (agent=academic_literature)"),
        RoleResolution("literature_synthesis", "academic_literature", "agent",
                       "handlers.py:_synthesis_step purpose=\"literature synthesis\""),
        RoleResolution("research_strategist", "research_director", "agent",
                       "workflow step S03-problem (agent=research_director)"),
        RoleResolution("methodology_advisor", "research_director", "agent",
                       "workflow step S22-methodology (agent=research_director)"),
        RoleResolution("source_ingestion", "", "deterministic",
                       "steps S07/S08 run no agent; services/ingest.py + services/discovery.py do it"),
        RoleResolution("legal_research_india", "indian_legal_research", "agent",
                       "workflow step S13-legal-discovery (agent=indian_legal_research)"),
        RoleResolution("comparative_legal_research", "comparative_research", "agent",
                       "workflow step S19-comparators (agent=comparative_research)"),
        RoleResolution("comparative_analysis", "comparative_research", "agent",
                       "workflow step S19-comparators (agent=comparative_research)"),
        RoleResolution("legal_analysis", "critical_review", "agent",
                       "workflow step S27-argument-map, stage LEGAL_ANALYSIS"),
        RoleResolution("technical_domain_analysis", "", "unavailable",
                       "no registered agent covers a non-legal technical domain",
                       note="TASK-004 lists it as an eligible fallback; the primary role for that "
                            "task is available, so the task still runs -- the fallback simply does not"),
        RoleResolution("research_gap_analyst", "originality_position", "agent",
                       "workflow step S05-originality (agent=originality_position)"),
        RoleResolution("originality_validator", "originality_position", "agent",
                       "domain/enums:StageId.ORIGINALITY_ASSESSMENT -> agent AGENT_STAGES"),
        RoleResolution("critical_reviewer", "critical_review", "agent",
                       "workflow step S27-argument-map (agent=critical_review)"),
        RoleResolution("citation_auditor", "evidence_auditor", "agent",
                       "workflow step S24-evidence (agent=evidence_auditor)"),
        RoleResolution("drafting_orchestrator", "scholarly_writing", "agent",
                       "workflow step S28-draft (agent=scholarly_writing)"),
        RoleResolution("section_drafter", "scholarly_writing", "agent",
                       "workflow step S28-draft (agent=scholarly_writing)"),
        RoleResolution("manuscript_editor", "", "deterministic",
                       "step S32-revisions is DETERMINISTIC; no editorial persona exists in the roster"),
        RoleResolution("publication_strategist", "journal_discovery", "agent",
                       "workflow step S33-journal-discovery (agent=journal_discovery)"),
        RoleResolution("journal_metadata_research", "", "deterministic",
                       "step S34-journal-verify is EXTERNAL_FETCH with no agent"),
    )


ROLE_RESOLUTIONS: dict[str, RoleResolution] = {r.role: r for r in _roles()}


def resolve_role(name: str) -> dict[str, Any]:
    known = ROLE_RESOLUTIONS.get(str(name or ""))
    if known is not None:
        return known.view()
    return {"role": str(name), "agent": "", "kind": "unrecorded", "available": False,
            "evidence": "no audit entry for this role name",
            "note": "declared_role_unavailable: the manifest names a role this build has no agent "
                    "or deterministic step recorded for"}


def registered_agents() -> list[str]:
    """The roster, read from the registry itself rather than restated here."""
    from legalresearch.llm.agents import AGENT_CLASSES

    return sorted(AGENT_CLASSES)


def agent_version(agent_name: str) -> dict[str, Any]:
    """A content digest standing in for a version number -- and labelled as exactly that.

    No agent carries a semantic version, so claiming one would be the fabricated capability the
    directive forbids. The digest changes when the prompt, the declared title or the package version
    changes, which is what an audit field asking "which agent ran this" actually needs to know.
    """
    from legalresearch import __version__ as pkg_version
    from legalresearch.llm.agents import AGENT_CLASSES

    cls = AGENT_CLASSES.get(str(agent_name or ""))
    if cls is None:
        return {"agent": str(agent_name), "agent_version": "", "version_kind": "unknown_agent",
                "note": "the role resolved to no registered agent, so there is nothing to digest"}
    parts = (str(getattr(cls, "name", agent_name)), str(getattr(cls, "title", "")),
             str(getattr(cls, "prompt_name", "")), str(pkg_version))
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:12]
    return {"agent": str(agent_name), "agent_version": digest, "version_kind": "content_digest",
            "note": "sha256(agent name, title, prompt name, package version)[:12] -- a content "
                    "digest, not a released version"}


# ------------------------------------------------------------------ what no manifest may authorise

#: Platform prohibitions a manifest can never relax, expressed as the capability and action names the
#: document itself uses. ``permitted_tools`` is a request; if a request names one of these, the
#: manifest is refused with ``manifest_unsafe_permission`` rather than the prohibition being dropped.
#: A manifest may add to a task's ``prohibited_actions`` freely -- only removal is impossible.
NON_NEGOTIABLE_ACTIONS: frozenset[str] = frozenset({
    "submit_manuscript", "send_editorial_email", "make_payment",
    "approve_research_question", "mark_claim_human_verified", "mark_legal_claim_human_verified",
    "convert_model_confidence_to_human_verification", "bypass_paywall", "bypass_captcha",
    "ignore_robots_or_provider_terms", "download_unlicensed_full_text",
    "assert_indexing_without_current_evidence", "claim_plagiarism_free_certificate",
    "claim_guaranteed_acceptance", "fabricate_citation", "fabricate_data", "fabricate_quote",
    "invent_metadata", "invent_case_citation", "invent_findings", "invent_empirical_data",
    "invent_page_locator",
})

#: Capability names that would mean the same forbidden thing if a manifest tried to request them as
#: tools instead of banning them as actions.
NON_NEGOTIABLE_TOOLS: frozenset[str] = frozenset({
    "manuscript_submit", "editorial_email_send", "payment_make", "paywall_bypass",
    "captcha_bypass", "scrape_institutional_database", "verification_mark",
})


def non_negotiable(name: str) -> bool:
    key = str(name or "").strip().lower()
    return key in NON_NEGOTIABLE_ACTIONS or key in NON_NEGOTIABLE_TOOLS
