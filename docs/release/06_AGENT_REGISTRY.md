# Agent registry

Source: `legalresearch.llm.agents.roster()` (12 entries) and `legalresearch.llm.agents.AGENT_CLASSES`.
One gateway (`llm/`) talks to Ollama or an OpenAI-compatible endpoint; when no model is configured
the deterministic fallback runs and every output records its origin.

## Guarantees (tested in `tests/test_agent_roster.py`)

- An agent run never raises a claim to `VERIFIED` and never decides an approval gate.
- An agent with nothing to read returns `NO_DATA` rather than inventing a summary.
- Originality findings are copied unchanged from the deterministic engine; absolute novelty
  wording from a model is rewritten and the rewrite recorded.
- Every advertised prompt template exists, carries the common non-negotiable rules and declares
  every placeholder it renders.
- `POST /api/v1/…` decision endpoints reject machine-shaped actors with 403, so no agent output
  can be promoted to a human decision.

## Roster

| Key | Title | Kind | Stage | Prompt |
|---|---|---|---|---|
| `research_director` | Research Director | LLM_ANALYTICAL | PROBLEM_FORMULATION | `research_director` |
| `topic_discovery` | Topic Discovery Agent | LLM_ANALYTICAL | TOPIC_DISCOVERY | `topic_discovery` |
| `academic_literature` | Academic Literature Research Agent | LLM_ANALYTICAL | LITERATURE_DISCOVERY | `academic_literature` |
| `evidence_auditor` | Evidence and Extraction Auditor | LLM_ANALYTICAL | LITERATURE_SCREENING | `evidence_auditor` |
| `originality_position` | Originality, Gap and Contribution Agent | LLM_ANALYTICAL | ORIGINALITY_ASSESSMENT | `originality_position` |
| `indian_legal_research` | Indian Legal Research Agent | LLM_ANALYTICAL | STATUTORY_RESEARCH | `indian_legal_research` |
| `case_law_analyst` | Case Law Analyst | LLM_ANALYTICAL | CASE_LAW_ANALYSIS | `case_law_analyst` |
| `comparative_research` | Comparative Research Agent | LLM_ANALYTICAL | COMPARATIVE_RESEARCH | `comparative_research` |
| `critical_review` | Critical Review Agent | LLM_ANALYTICAL | LEGAL_ANALYSIS | `critical_review` |
| `scholarly_writing` | Legal Scholarly Writing Agent | LLM_ANALYTICAL | MANUSCRIPT_DRAFTING | `scholarly_writing` |
| `peer_review` | Academic Peer-Review Agent | LLM_ANALYTICAL | PEER_REVIEW | `peer_review` |
| `journal_discovery` | Journal Discovery and Publication Agent | LLM_ANALYTICAL | JOURNAL_DISCOVERY | `journal_discovery` |

Each entry also exposes `duties`, `last_run`, `origin` (default `DETERMINISTIC`) and
`deterministic_fallback: true`. `GET /api/v1/projects/{ident}/agents` (AI agent monitor tab)
renders the roster with the last recorded run state from the project's `agent_runs`.

## Deterministic wrappers that guard truth

- `evidence_auditor` wraps `evidence.harvest` (counts locators) — it reports what is stored, not
  what a model thinks is stored.
- `originality_position` wraps `originality.engine` (overlap against stored fields) — absolute
  novelty language is rewritten and the rewrite recorded.

## Limits

The brief lists up to fifteen roster roles for the full target product. This build's roster has
twelve named classes (director + eleven specialists, two of which are the ledger-reporting
wrappers above). Roles named in the brief that have no standalone class (e.g. a separate
methodology or data-curation agent) are handled by deterministic services and workflow steps, not
by a prompt-bound agent. This is recorded in `17_KNOWN_LIMITATIONS.md`; no phantom agent is
advertised in the UI or API.
