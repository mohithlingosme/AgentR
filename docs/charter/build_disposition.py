"""Build the feature disposition register required by LRAI-AUD-002.

Grain: a "feature" is a deployed capability boundary -- an API tag plus its service module, tables and
UI tab -- not a file. Dispositions follow the charter vocabulary: PRESERVE (behaviour is the contract,
keep it), EXTEND (the shape is right, the coverage is not), REFACTOR (right behaviour, wrong seams),
REPLACE (the design is wrong), DEPRECATE (keep reachable, stop growing), REMOVE (delete), DEFER
(blocked on an undecided product decision -- never on an invented value).

Every row carries how it was established: `measured` (observed running), `inspected` (read in source),
or `inventory` (counted from an artefact). Nothing here claims a feature works because a document says so.
"""
from __future__ import annotations

import csv
import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
CHARTER = HERE

# name, surface evidence, disposition, how established, requirements served, note
FEATURES: list[tuple[str, str, str, str, str, str]] = [
    ("Projects and workspace",
     "routes/projects.py (9 ops), 18 tabs in frontend/src/tabs/index.ts rendered at ProjectWorkspace.tsx:133",
     "PRESERVE", "measured", "REQ-001, REQ-004",
     "The 18-tab workspace is the live answer to DEC-015; creation, detail and journey start were observed working."),
    ("Topic discovery and approval",
     "routes/planning.py (12 ops), planning/topics.py, topic_candidates table, tab 'Topic discovery'",
     "PRESERVE", "measured", "REQ-004, REQ-005, REQ-016",
     "Live: candidates generated offline (10 rows), run parked at choose_topic, decision is human-only and refused for AGENT."),
    ("Research protocol and charter",
     "planning/protocol.py, research_charter_versions, research_iterations, tab 'Research protocol'",
     "EXTEND", "inspected", "REQ-027, REQ-028, REQ-029, REQ-033",
     "Versioned protocol with request_approval exists; charter/iteration tables are absent on the live workspace (DISC-018)."),
    ("Research questions",
     "routes/questions.py (8 ops), tab 'Research questions'",
     "PRESERVE", "inspected", "REQ-033, REQ-036",
     "Questions carry jurisdiction and element decomposition; no duplication found."),
    ("Literature and citations",
     "routes/library.py (17 ops), library.py service, citation_verifications, tab 'Literature'",
     "PRESERVE", "inspected", "REQ-019, REQ-059",
     "Metadata/abstract/full-text separation is modelled; FTS mirrors build on a fresh install (100 objects)."),
    ("Legal authorities and case law",
     "routes/legal.py (21 ops), legal_asof.py, tabs 'Legal authorities' + 'Case law'",
     "EXTEND", "inspected", "REQ-035, REQ-036, REQ-037",
     "As-of date awareness is a dedicated module; contrary-authority reporting depends on a table the live DB lacks."),
    ("ROQE qualification scoring",
     "services/evaluation.py, qualification_{assessments,criterion_scores,decisions,evidence}, routes/analysis.py (9 ops)",
     "DEFER", "inventory", "REQ-009, REQ-010, REQ-011, REQ-012, REQ-014, REQ-015",
     "Structure is present; the rubric weights and thresholds are open charter decision DEC-001 (DISC-012). No value is invented."),
    ("Originality and prior-art",
     "originality/engine.py, routes/originality.py (5 ops), tab 'Research gaps'",
     "PRESERVE", "inspected", "REQ-006, REQ-007, REQ-008",
     "engine.py opens a gate through request_approval; test_truthful_claims.py pins the no-claim-from-empty-search rule."),
    ("Source access rights (ARCS)",
     "routes/source_access.py (7 ops), source_rights_profiles, source_access_cases, access_attempts, intake_records",
     "EXTEND", "inspected", "REQ-017, REQ-018, REQ-021, REQ-022",
     "Permission axes are modelled per action; the whole family is absent from the live workspace until it is migrated."),
    ("Journal landscape and fit",
     "routes/journals.py (15 ops), journals/shortlist.py, tab 'Journal discovery'",
     "PRESERVE", "measured", "REQ-023, REQ-024, REQ-025",
     "Eight-factor fit and legitimacy state are computed from stored metadata only; the gate text says so verbatim."),
    ("CFP handling",
     "routes/cfp.py (10 ops)",
     "PRESERVE", "inventory", "REQ-026",
     "Extends the existing subsystem rather than duplicating it; counted from api-operations.json."),
    ("Manuscript production",
     "routes/manuscript.py (21 ops), manuscript_adaptations, footnote_maps, tab 'Manuscript'",
     "EXTEND", "inspected", "REQ-038, REQ-040, REQ-041, REQ-042",
     "Journal-neutral master and adaptation tables exist; native Word footnotes are a release-blocker item to verify, not assume."),
    ("Peer review and readiness",
     "evaluation_runs, reviewer_responses, readiness_assessments, services/readiness.py, tabs 'Peer review' + 'Readiness & gates'",
     "EXTEND", "inspected", "REQ-043, REQ-044, REQ-060",
     "Review matrix dimensions are modelled; held-out human-reviewed benchmark reporting is still open (DEFER until a frozen snapshot exists)."),
    ("Publication package",
     "routes/publication.py, submission_packages, tab 'Publication'",
     "EXTEND", "inspected", "REQ-045, REQ-046",
     "Completeness manifest path exists; submission, email, signature and payment stay human-only and unautomated."),
    ("Academic portfolio",
     "routes/portfolio.py (10 ops), portfolios, portfolio_items, value_estimates, tab n/a",
     "EXTEND", "inventory", "REQ-047, REQ-048",
     "Migration step 15 'portfolio_value' creates them; the head step is 16 'novelty_classification'; "
     "the live workspace has reached neither."),
    ("Cost control and budgets",
     "routes/costs.py (7 ops), cost/ledger.py, tab 'Project settings'",
     "PRESERVE", "measured", "REQ-030, REQ-058",
     "Live refusals observed: machine budget raise 403 human_actor_required, paid-API switch 409 paid_api_switch_not_here."),
    ("Approvals and gates",
     "routes/approvals.py (6 ops), services/approval_packet.py, approval_records",
     "REFACTOR", "measured", "REQ-030, REQ-039, REQ-057",
     "Two gate contracts coexist (DISC-016): pipeline gates open a PENDING record when they park, the topic gate writes its record at decision time, so the approvals inbox cannot show what waits."),
    ("Flow orchestration",
     "orchestration/{flow_runner,directed,engine,handlers}.py, flow_runs, run_queue, run_events",
     "PRESERVE", "measured", "REQ-004, REQ-032, REQ-056, REQ-057",
     "Queue rows, lease, fencing and append-only events observed directly on a disposable DB; migration steps 5 and 7 add them."),
    ("Jobs and scheduling",
     "routes/jobs.py (11 ops), scheduled_jobs, scheduler service",
     "PRESERVE", "inspected", "REQ-029, REQ-032",
     "Disabled by default (enable_scheduler false) and forced disabled on import -- verified in the restore round trip."),
    ("Provider adapters",
     "21 adapter classes in providers/, registry.py FREE-class assertion, capabilities.py",
     "PRESERVE", "inspected", "REQ-020, REQ-052, REQ-053",
     "registry.py:66 raises on any non-free scholarly class; per-provider pacing lives in request_min_interval_ms."),
    ("HTTP gateway and network guards",
     "http gateway module, tests/{test_offline_guard,test_ssrf_guard,test_bind_policy}.py",
     "PRESERVE", "measured", "REQ-020, REQ-053, REQ-054",
     "Whole journey ran with LRP_OFFLINE_MODE=true and still produced candidates, which proves the offline path, not the online one."),
    ("LLM gateway and tools",
     "llm/gateway.py, routes/research_tools.py (10 ops), research_tool_connections",
     "EXTEND", "inspected", "REQ-011, REQ-055",
     "Backend defaults to 'none'; gateway opens an approval record for paid tiers. Least-privilege enforcement per tool is the open half."),
    ("Evidence ledger",
     "routes/evidence.py (14 ops), evidence_reviews, tab 'Evidence ledger'",
     "EXTEND", "inspected", "REQ-012, REQ-038, REQ-039",
     "Locator persistence into sections and exports is the requirement that still needs proof."),
    ("Ops: backup, export, restore",
     "routes/ops.py (17 ops), ops/export_project.py, backups dir",
     "EXTEND", "measured", "REQ-058, REQ-061",
     "Import defect (globally unique flow_runs.code) found live and fixed with a regression test; clean-target verified restore remains open."),
    ("Environment and settings manager",
     "routes/environment.py (6 ops), services/environment_config.py, tab 'Project settings'",
     "PRESERVE", "inspected", "REQ-049, REQ-050, REQ-051",
     "config.public_dict() masks api_key/token/secret/password; LRP_ prefix prevents unrelated shell collisions."),
    ("Researcher profile",
     "routes/profile.py (6 ops) and routes/profiles.py (4 ops)",
     "REFACTOR", "measured", "REQ-003, REQ-049",
     "Two modules and two OpenAPI tags for one concept; profile.py is deliberately ungated, which USER_GUIDE.md:272 contradicts (DISC-014)."),
    ("AI agent monitor",
     "routes/intelligence.py (22 ops), agent roster service, tab 'AI agent monitor'",
     "EXTEND", "inspected", "REQ-001, REQ-055",
     "Largest tag by operation count; actor model (x-actor / x-actor-kind) is the seam that must stay machine-shaped by default."),
    ("Legacy Streamlit UI",
     "README.md:107 marks it deprecated; 13 pages vs the 18-tab React workspace",
     "DEPRECATE", "measured", "REQ-049, REQ-061",
     "Keep reachable during WP-06 so nothing is lost, stop adding to it, and remove only against a signed-off parity list."),
    ("Traceability and register artefacts",
     "docs/charter/build_traceability.py -> traceability.csv, TRACEABILITY.md",
     "PRESERVE", "measured", "REQ-062",
     "Reproduces charter totals 164/899/62 with zero coverage gaps; task-level test mapping is the next increment."),
]

# req_id -> (feature, disposition, why, how established)
REQS: dict[str, tuple[str, str, str, str]] = {
    "REQ-001": ("Source access rights (ARCS)", "EXTEND", "Three intake origins exist as separate routes and tables; the register must carry origin through to the project.", "inspected"),
    "REQ-002": ("Source access rights (ARCS)", "EXTEND", "opportunity_sources and opportunity_pipeline_events hold provenance; deadline coverage needs proof.", "inventory"),
    "REQ-003": ("Researcher profile", "REFACTOR", "profile_versions service exists; the profile surface is split across two modules.", "measured"),
    "REQ-004": ("Flow orchestration", "PRESERVE", "Observed live: the flow parks at a human action and a machine actor cannot advance it.", "measured"),
    "REQ-005": ("Topic discovery and approval", "EXTEND", "Preliminary feasibility is bounded by max_steps; the ordering guarantee needs a test.", "measured"),
    "REQ-006": ("Literature and citations", "EXTEND", "search_runs and discovery_runs record query, provider and limits; both tables are absent on the live DB.", "inventory"),
    "REQ-007": ("Originality and prior-art", "EXTEND", "Gap tab and contrary-work path exist; citation expansion coverage is partial.", "inspected"),
    "REQ-008": ("Originality and prior-art", "PRESERVE", "test_truthful_claims.py pins the rule; no novelty claim is derived from an empty result.", "inspected"),
    "REQ-009": ("ROQE qualification scoring", "DEFER", "Gate structure exists; the non-compensatory weight set is charter DEC-001 and is not invented here.", "inventory"),
    "REQ-010": ("ROQE qualification scoring", "DEFER", "Rubric versioning is modelled; anchored 0-5 weights await DEC-001.", "inventory"),
    "REQ-011": ("ROQE qualification scoring", "EXTEND", "Deterministic calculation is the design; proving the LLM cannot set the final number needs an adversarial test.", "inspected"),
    "REQ-012": ("Evidence ledger", "EXTEND", "qualification_evidence carries evidence per score; assessor and limitations fields need coverage across every gate.", "inspected"),
    "REQ-013": ("ROQE qualification scoring", "EXTEND", "ECI must stay a separate object and never a probability; wording surfaces in analysis copy.", "inspected"),
    "REQ-014": ("ROQE qualification scoring", "EXTEND", "Sensitivity output is analysis territory; ranking-stability reporting is not yet measured.", "inspected"),
    "REQ-015": ("ROQE qualification scoring", "DEFER", "'No pass means no recommendation' needs the DEC-001 thresholds to be testable.", "inventory"),
    "REQ-016": ("Topic discovery and approval", "PRESERVE", "Rejections stay as rows with status and decision note; nothing is deleted on reject.", "measured"),
    "REQ-017": ("Source access rights (ARCS)", "EXTEND", "Five permission axes are modelled in source_rights_profiles; each needs a UI and export path.", "inventory"),
    "REQ-018": ("Source access rights (ARCS)", "EXTEND", "Location, version, licence and access method are columns; coverage from upload to export is the work.", "inventory"),
    "REQ-019": ("Literature and citations", "PRESERVE", "Document kinds separate metadata, abstract, full text, accepted manuscript and version of record.", "inspected"),
    "REQ-020": ("HTTP gateway and network guards", "PRESERVE", "Bypass is structurally refused: free-class registry assertion, offline guard tests, per-provider pacing.", "measured"),
    "REQ-021": ("Legal authorities and case law", "EXTEND", "Blocker plus impact report for a critical missing source is a readiness interaction, not built out.", "inspected"),
    "REQ-022": ("Source access rights (ARCS)", "EXTEND", "Uploads carry provenance; the rights-review queue for manual access needs the ARCS tables live.", "measured"),
    "REQ-023": ("Journal landscape and fit", "PRESERVE", "Directed flow scans venues early and opens the target gate late; that ordering is the requirement.", "measured"),
    "REQ-024": ("Journal landscape and fit", "PRESERVE", "legitimacy_state and fit score are separate fields computed independently.", "inspected"),
    "REQ-025": ("Journal landscape and fit", "PRESERVE", "Eight-factor fit plus diligence dimensions already ship; charter says reuse, not rebuild.", "inspected"),
    "REQ-026": ("CFP handling", "PRESERVE", "cfp.py extends the existing library and evidence surfaces; no parallel CFP store found.", "inventory"),
    "REQ-027": ("Research protocol and charter", "EXTEND", "research_charter_versions is the right table; approval-binding enforcement needs proof.", "inventory"),
    "REQ-028": ("Research protocol and charter", "EXTEND", "research_iterations models objective/evidence/objections; sufficiency judgement is not yet surfaced.", "inventory"),
    "REQ-029": ("Research questions", "EXTEND", "Minor refinement must be audited; audit() exists, the refinement path needs the event.", "inspected"),
    "REQ-030": ("Approvals and gates", "REFACTOR", "Material changes need approval, but two gate contracts mean the inbox is unreliable (DISC-016).", "measured"),
    "REQ-031": ("Manuscript production", "EXTEND", "stale_output_marks is the intended mechanism; propagation from a change request is unproven.", "inventory"),
    "REQ-032": ("Flow orchestration", "EXTEND", "max_steps, stop_reason and pause/cancel exist; explicit stopping rules per phase are the gap.", "measured"),
    "REQ-033": ("Research questions", "EXTEND", "Method combination with rationale and integration notes needs a first-class record.", "inspected"),
    "REQ-034": ("Evidence ledger", "EXTEND", "samples/dataset.py covers empirical gates; ethics, consent, sampling and governance fields need coverage.", "inspected"),
    "REQ-035": ("Legal authorities and case law", "PRESERVE", "legal_asof.py is date-aware and keeps UNKNOWN distinct from 'not found'.", "inspected"),
    "REQ-036": ("Legal authorities and case law", "EXTEND", "Case-treatment relationships are controlled vocabulary; hierarchy-awareness needs a test.", "inspected"),
    "REQ-037": ("Legal authorities and case law", "EXTEND", "contrary_authority_reports table exists and is mandatory-gated in the originality engine.", "inventory"),
    "REQ-038": ("Evidence ledger", "EXTEND", "Locators persist into manuscript sections; export persistence is the open half.", "inspected"),
    "REQ-039": ("Approvals and gates", "PRESERVE", "decide_approval refuses a non-human signer on its own; the machine/human boundary is enforced twice.", "measured"),
    "REQ-040": ("Manuscript production", "EXTEND", "Master plus adaptations is the model; guaranteeing the master stays journal-neutral needs a rule.", "inspected"),
    "REQ-041": ("Manuscript production", "EXTEND", "manuscript_adaptations should point at a requirement snapshot version, not a live venue row.", "inventory"),
    "REQ-042": ("Manuscript production", "EXTEND", "footnote_maps exists to support native Word footnotes; the DOCX writer is the deliverable.", "inventory"),
    "REQ-043": ("Peer review and readiness", "EXTEND", "Ten review dimensions are modelled as evaluation_runs plus reviewer_responses.", "inventory"),
    "REQ-044": ("Peer review and readiness", "PRESERVE", "services/readiness.py is the blocking surface; the flow's readiness value was observed live.", "measured"),
    "REQ-045": ("Publication package", "EXTEND", "submission_packages plus a completeness manifest; the manifest content rules are open.", "inventory"),
    "REQ-046": ("Publication package", "PRESERVE", "Nothing in the platform sends, signs or pays; cost guard and approval routes state it.", "measured"),
    "REQ-047": ("Academic portfolio", "EXTEND", "portfolios/portfolio_items arrive with migration step 15, one below the head step 16; verified DOI facts are the requirement.", "inventory"),
    "REQ-048": ("Academic portfolio", "EXTEND", "value_estimates separates actual, confirmed, pending and estimated; UI must not collapse them.", "inventory"),
    "REQ-049": ("Environment and settings manager", "PRESERVE", "Allowlisted LRP_ settings with validation; the paid-API switch is deliberately not in this route.", "measured"),
    "REQ-050": ("Environment and settings manager", "PRESERVE", "public_dict() masks api_key/token/secret/password; secrets are environment-only by construction.", "inspected"),
    "REQ-051": ("Environment and settings manager", "EXTEND", "Atomic validated save exists; showing environment precedence honestly in the UI is open.", "inspected"),
    "REQ-052": ("Provider adapters", "EXTEND", "provider_capability_snapshots is the right object; live evidence reconciliation is not running.", "inventory"),
    "REQ-053": ("HTTP gateway and network guards", "PRESERVE", "Adapters reach the network through the gateway only; offline mode short-circuits every probe.", "measured"),
    "REQ-054": ("HTTP gateway and network guards", "PRESERVE", "test_ssrf_guard.py plus bind policy and offline tests are the required coverage.", "inspected"),
    "REQ-055": ("LLM gateway and tools", "EXTEND", "Tool allow-listing exists per connection; treating retrieved text as untrusted input needs adversarial tests.", "inspected"),
    "REQ-056": ("Flow orchestration", "PRESERVE", "Idempotency, lease, fencing, reclaim and append-only events are tested and were read directly from run_queue.", "measured"),
    "REQ-057": ("Approvals and gates", "EXTEND", "test_gate_transactions.py covers the transaction; per-gate adversarial coverage is uneven (DISC-007).", "inspected"),
    "REQ-058": ("Ops: backup, export, restore", "EXTEND", "Export/import round trip proven live after the fix; verified restore on a clean target is outstanding.", "measured"),
    "REQ-059": ("Literature and citations", "EXTEND", "search_runs make discovery reproducible; version pinning of sources is partial.", "inventory"),
    "REQ-060": ("Peer review and readiness", "DEFER", "Held-out human-reviewed benchmark cases do not exist yet; no false pass/reject rate may be reported before they do.", "inventory"),
    "REQ-061": ("Ops: backup, export, restore", "EXTEND", "Journey probes ran offline against a disposable instance; real-source E2E proof must be labelled separately from mocks.", "measured"),
    "REQ-062": ("Traceability and register artefacts", "PRESERVE", "Canonical register built and reproducing charter totals.", "measured"),
}


def main() -> None:
    counts: dict[str, int] = {}
    for row in FEATURES:
        counts[row[2]] = counts.get(row[2], 0) + 1
    req_counts: dict[str, int] = {}
    for _, d, _, _ in REQS.values():
        req_counts[d] = req_counts.get(d, 0) + 1

    lines = [
        "# Feature disposition register (LRAI-AUD-002)",
        "",
        "Built by `docs/charter/build_disposition.py`. One row per deployed capability boundary, then one",
        "row per charter requirement. Dispositions are planning judgements about code that was measured or",
        "read in this audit -- never a claim that a feature works because a document says it does.",
        "",
        "## Totals",
        "",
        f"- features: {len(FEATURES)} · requirements: {len(REQS)} of 62",
        "- by feature disposition: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())),
        "- by requirement disposition: " + ", ".join(f"{k} {v}" for k, v in sorted(req_counts.items())),
        "- DEFER rows are blocked on an undecided charter decision (DEC-001 rubric weights, frozen benchmark",
        "  snapshot) -- they are not filled with an invented value.",
        "",
        "## Feature dispositions",
        "",
        "| feature | surface evidence | disposition | established by | requirements | note |",
        "|---|---|---|---|---|---|",
    ]
    for name, surface, disp, how, reqs, note in FEATURES:
        lines.append(f"| {name} | {surface} | **{disp}** | {how} | {reqs} | {note} |")

    lines += [
        "",
        "## Requirement dispositions",
        "",
        "| req | requirement | feature | disposition | established by | why |",
        "|---|---|---|---|---|---|",
    ]
    text = {r["req_id"]: r["requirement"] for r in csv.DictReader(
        open(CHARTER / "requirements-traceability.csv", encoding="utf-8-sig"))}
    for rid in sorted(REQS):
        feat, disp, why, how = REQS[rid]
        lines.append(f"| {rid} | {text.get(rid, '')[:96]} | {feat} | **{disp}** | {how} | {why} |")

    lines += [
        "",
        "## Reading notes",
        "",
        "- `established by` is the evidence class: **measured** means observed on a running disposable",
        "  instance (`journey_probe3.py`), **inspected** means read in source with the file named in the",
        "  feature row, **inventory** means counted from a generated artefact (`api-operations.json`,",
        "  migration steps, table list). Inventory evidence never supports a working claim.",
        "- Every REFACTOR row has a discrepancy id behind it: DISC-014 and DISC-016 for the profile and gate",
        "  surfaces. Every EXTEND row whose tables are in the unapplied migration band is also gated on",
        "  DISC-018, which only the operator can clear by running `legalresearch migrate`.",
        "- No disposition in this register authorises deletion. DEPRECATE means stop growing the surface and",
        "  prove parity before any REMOVE is proposed.",
        "",
    ]
    (CHARTER / "FEATURE_DISPOSITION.md").write_text("\n".join(lines), encoding="utf-8")
    with open(CHARTER / "feature-disposition.csv", "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["grain", "id", "name", "disposition", "evidence_class", "surface", "requirements", "note"])
        for i, (name, surface, disp, how, reqs, note) in enumerate(FEATURES, 1):
            w.writerow(["feature", f"FTR-{i:03d}", name, disp, how, surface, reqs, note])
        for rid, (feat, disp, why, how) in sorted(REQS.items()):
            w.writerow(["requirement", rid, feat, disp, how, "", text.get(rid, ""), why])
    print(f"features={len(FEATURES)} reqs={len(REQS)} counts={counts}")
    print("wrote FEATURE_DISPOSITION.md and feature-disposition.csv")


if __name__ == "__main__":
    main()
