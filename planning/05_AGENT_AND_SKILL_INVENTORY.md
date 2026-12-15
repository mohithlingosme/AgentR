# 05 — Agent and Skill Inventory

**Purpose:** distinguish three different things the word "agent" or "skill" refers to in this product, and record what each can and cannot do.

| Term | What it means here | Where it lives |
|---|---|---|
| **Runtime agent** | A named LLM role invoked by a workflow step, with a deterministic fallback | `src/legalresearch/llm/agents/` |
| **Runtime capability / tab** | A product surface that performs deterministic processing or displays records | `src/legalresearch/**`, `frontend/src/tabs/` |
| **Qoder extension** | A development-time Skill, Agent, Command, Hook or Plugin that helps a developer work on this repository | proposed in `24_QODER_PLUGIN_SKILLS_SPEC.md`; nothing installed yet |

Conflating these would produce a plan that installs a Qoder plugin and believes it changed the running application. It would not.

---

## 1. Runtime agents (12)

All agents inherit `llm/agents/base.py`. Every call:

- is attributed a provenance label (`AI_INFERENCE`, `AI_EXTRACTION` or `DETERMINISTIC_FALLBACK`);
- persists `machine_generated=True` and `requires_human_review=True`;
- may be skipped in favour of a deterministic result when the model is unavailable, offline, or refused by the budget/approval gate;
- is fenced by deterministic code that strips invented record codes and absolute claims where the agent is prone to them.

| # | Agent id | Invoked by step(s) | Job | Deterministic fallback | Notable guardrail |
|---:|---|---|---|---|---|
| 1 | `topic_discovery` | S02 | Score candidate topics against recorded signals | rubric scoring | every score published with rubric and inputs |
| 2 | `research_director` | S03, S22 | Fix questions/plan; choose methodology and limits | structured defaults | S22 can raise `HUMAN_SUBJECTS` |
| 3 | `originality_position` | S05 | Restate the contribution the engine can support | engine report | `_scrub` removes absolute novelty language; `no_certificate` |
| 4 | `indian_legal_research` | S13 | Collect statutory/regulatory instruments | provider records | official source first; binding/commentary/guidance separated |
| 5 | `case_law_analyst` | S16, S17 | Locate judgments; analyse ratio/obiter/bench/treatment | metadata-only record | unread judgment keeps `ratio_decidendi` empty |
| 6 | `comparative_research` | S19 | Select and justify comparator jurisdictions | jurisdiction defaults | foreign law recorded as never binding in India |
| 7 | `evidence_auditor` | S24 | Extract claims and attach evidence with locators | regex harvest | cannot verify; reports claims without locators |
| 8 | `academic_literature` | S26 | Synthesise literature into findings | theme/claim summary | structured as answers to registered questions |
| 9 | `critical_review` | S27 | Challenge the assembled position | deterministic checks | objections carried into the draft |
| 10 | `scholarly_writing` | S28 | Draft manuscript sections | template scaffold | citation markers only; unsupported text flagged |
| 11 | `peer_review` | S31 | Referee-style review | deterministic report | recommendation floor never returns `accept` |
| 12 | `journal_discovery` | S33 | Find candidate venues | stored rows | model-suggested indexing upgrades refused |

### Agent contract details

| Property | Value | Evidence |
|---|---|---|
| Backend default | `none` (no model) | `config.py:154` |
| Local backend | Ollama, `qwen2.5:7b-instruct` | `config.py:156-157` |
| Hosted backend | `openai_compatible`, key required | `config.py:158-168` |
| Unattended refusal | governed by `LRP_AUTO_RUN_LLM_TASKS`; `attended=True` bypasses | `llm/gateway.py:345-354` |
| Confidentiality | manuscript text requires `allow_manuscript_text_to_external_llm`; otherwise `EXTERNAL_MODEL_UPLOAD` approval | `gateway.py:370-418` |
| Cost class | hosted calls are `OPTIONAL_PAID` unless operator asserts a free tier | `gateway.py:377-389` |
| JSON repair | one retry | `gateway.py:270-285` |
| Error redaction | provider error bodies redacted | `gateway.py:618-626` |
| Persistence | run records in `settings_overrides`; LLM calls in `llm_calls` | `analysis` routes, models |

### What no agent may do

- approve a human gate;
- verify a claim;
- assert that a source exists or that a pinpoint is correct;
- mark its own output human-verified;
- submit a manuscript, contact an editor, or pay a fee;
- present a certificate of originality;
- upgrade an indexing claim based on its own suggestion.

These are code-level refusals, not prompt instructions. That distinction is the strongest integrity property of the product.

---

## 2. Runtime capability inventory (17 tabs)

| Tab | Primary backend routes | Deterministic core | AI involvement | Write actions |
|---|---|---|---|---|
| Overview | `/projects/{id}/overview`, `/pipeline/*`, `/flow/*` | pipeline and run state | none | start/advance/resume/cancel |
| Topic discovery | `/planning/topics*` | scoring rubric | `topic_discovery` | create/score/decide/promote |
| Research protocol | `/planning/protocol*` | 15-field protocol | `research_director` | save/approve versions |
| Research questions | `/questions*` | question registry | none | create/update/review gaps |
| Literature | `/library/*` | search, screening, dedup, fulltext | none | search/ingest/screen/merge |
| Legal authorities | `/legal/*` | provision extraction, status | `indian_legal_research` | note/annotate |
| Case law | `/legal/cases`, `/treatment`, `/conflicts` | treatment matrix | `case_law_analyst` | read-only |
| Comparative | `/legal/comparative*` | depth grading | `comparative_research` | read-only |
| Research gaps | `/questions/gaps*` | gap derivation | none | review only |
| Evidence ledger | `/evidence/*` | quote containment, verification state | `evidence_auditor` | attach/unlink/verify (human only) |
| Research synthesis | `/synthesis*` | themes, coverage | `academic_literature` | refresh only |
| AI agent monitor | `/agents/*`, `/model-log` | run records | all agents | run individual/all |
| Manuscript | `/manuscript/*` | assembly, integrity, exports | `scholarly_writing`, `peer_review` | assemble/export |
| Peer review | `/reviews*` | deterministic report | `peer_review` | run simulated review |
| Journal discovery | `/journals/*` | scoring, legitimacy, requirements | `journal_discovery` | discover/assess/shortlist |
| Publication | `/journals/{id}/package`, `/submissions` | package, compliance | none | generate package; record submission |
| Project settings | `/projects/{id}` | settings, budget, deletion | none | edit/delete with confirmation |

**Read-only by design:** Case law and Comparative have no authoring route. **Partial:** Synthesis refresh only; Peer review simulated rounds only; Publication has no editorial timeline.

---

## 3. Deterministic subsystems often mistaken for agents

| Subsystem | Why it is not an agent | Evidence |
|---|---|---|
| Screening (S09) | keyword/rule scoring with recorded matched terms | `handlers.py`, `services/library.py` |
| Dedup review (S10) | lists candidates; deliberately merges nothing | `handlers.py:602-621` |
| Citation integrity (S29) | structural checks over markers and ledger | `citation/checks.py` |
| Originality (S05 engine) | weighted lexical overlap over the local corpus | `originality/engine.py:35,181` |
| Journal legitimacy | record-based checks; manual stubs for UGC/Scopus/WoS | `journals/legitimacy.py` |
| Budget controller | deterministic precheck with approval lookup | `cost/ledger.py:162-247` |
| Scholarly acquisition | adapter calls, canonical identity, resolver and access-state checks are deterministic; no LLM decides what to download | planned file 45, SA-03/06 |

Treating these as "AI" would overstate both their capability and their risk. Treating the agents as "just prompts" would understate the provenance and refusal machinery around them.

---

## 4. Gaps in the agent layer

| Gap | Classification | Consequence |
|---|---|---|
| No per-agent evaluation set or regression score | missing | model changes cannot be measured beyond deterministic fallbacks |
| No prompt version table | missing | prompts are code, but no record of which prompt produced which output |
| No agent-level cost ceiling independent of project ceiling | partial | a runaway agent is stopped only by project/run economics |
| Confidentiality flag is caller-supplied for most agents | partial | only manuscript writing passes the flag; other agents could send text unflagged |
| Agent output compaction truncates stored outputs | partial | `engine._compact` truncates; full output may not be auditable |
| No live model test in CI | not tested | quality claims rest on manual runs |

---

## 5. Qoder-side skills (development only)

No Qoder Skill, Agent, Command, Hook or Plugin is installed in this repository today. The proposed development suite is specified in `24_QODER_PLUGIN_SKILLS_SPEC.md`. It is a developer aid, not a runtime feature, and it must never be described to users as part of the application.

The separation to preserve in all future work:

- **Runtime agent** changes require application code, tests and migrations.
- **Qoder Skill** changes require only files under `.qoder/` or a plugin package, and affect only development sessions.
- A Qoder Skill cannot grant the running application a new provider, gate, export or database column.

---

## 6. Value Maximisation Engine agents

[13_VALUE_MAXIMISATION_ENGINE.md](file:///C:/Users/mohit/Desktop/agent_r/planning/13_VALUE_MAXIMISATION_ENGINE.md)
does **not** require a new runtime agent. Opportunity extraction, threshold checks, expected-value
arithmetic and portfolio aggregation are deterministic and testable. An LLM may be used only to
draft prose (fit statement, application draft) or to summarise a fetched official page; in that
case it is a labelled `LLM_ANALYTICAL` call with the existing provenance, cost and external-text
gate. It may not extract an amount, eligibility rule or deadline that is not present in the
source, and it may never set a confirmation state.

## 7. Scholarly acquisition agents

[45_SCHOLARLY_ACQUISITION_ENGINE.md](file:///C:/Users/mohit/Desktop/agent_r/planning/45_SCHOLARLY_ACQUISITION_ENGINE.md)
adds **no runtime agent**. Connectors, canonicalisation, the resolver, access-state checks,
licence/entitlement gates, retention and snowballing are deterministic and testable. An LLM may
summarise an already-captured document through the existing analytical path, but it cannot
choose to fetch, bypass an access control, classify a restricted item as full text, or set a
provider's live-verified state. The crawl is a queue-backed service, not an autonomous agent.
