# Workflow, states, approvals and stop rules

## 1. Core research workflow

- **47 steps over 16 stages** (`legalresearch.orchestration.workflow.workflow_overview()`), pinned
  in README by `tests/test_truthful_claims.py`.
- Stages (stored `StageId` values): `TOPIC_DISCOVERY`, `PROBLEM_FORMULATION`,
  `ORIGINALITY_ASSESSMENT`, `LITERATURE_DISCOVERY`, `LITERATURE_SCREENING`,
  `CITATION_NETWORK`, `STATUTORY_RESEARCH`, `CASE_LAW_ANALYSIS`, `COMPARATIVE_RESEARCH`,
  `METHODOLOGY_SELECTION`, `LITERATURE_SYNTHESIS`, `LEGAL_ANALYSIS`, `MANUSCRIPT_DRAFTING`,
  `PEER_REVIEW`, `JOURNAL_DISCOVERY`, `PUBLICATION_PREPARATION`.
- Each step has checkpoints, retries, timeouts (`deadline.py`) and a cancellation path
  (`cancellation.py`). State lives in the database, not in browser memory.

### 7 human approval gates (`workflow.gates_in_workflow()`)

| Code | Gate | Name | Stage |
|---|---|---|---|
| A01-thesis | FINAL_THESIS | Accept the working thesis | PROBLEM_FORMULATION |
| A02-originality | ORIGINALITY_CONCLUSION | Confirm the originality conclusion | ORIGINALITY_ASSESSMENT |
| A04-final-manuscript | FINAL_MANUSCRIPT | Approve the manuscript as final | MANUSCRIPT_DRAFTING |
| A05-journal | JOURNAL_SELECTION | Select the submission journal | JOURNAL_DISCOVERY |
| A06-contact-editor | CONTACT_EDITOR | Approve contacting an editor | PUBLICATION_PREPARATION |
| A07-submit | SUBMIT_PAPER | Approve submission of the paper | PUBLICATION_PREPARATION |
| A08-payment | MAKE_PAYMENT | Approve any publication fee | PUBLICATION_PREPARATION |

An approval is signed by a named human actor; a machine-shaped actor is refused (403). Even
when a gate does not block a later step (`blocks: []`), the record stays `PENDING` and the act it
covers is never performed by the platform. The platform never submits, emails or pays — A06/A07/A08
only record whether a human approved doing so.

### Durable guided flow

`flow_runs` + `run_queue` back the one-button guided flow on the Overview tab:
- one START per active project; duplicate START returns the same run (`created=false`);
- a backend worker advances it phase by phase over the same 47 steps (not a second pipeline);
- a process restart marks it `PAUSED` with "interrupted by a process restart; resume to continue";
- approving a gate resumes it automatically;
- the final panel states: no manuscript submitted, no editor emailed, no fee paid.

## 2. Growth-spine workflow states

### Opportunity pipeline
`Opportunity` (sources from three engines) → `ResearchCandidate` (proposed, attached to an
opportunity) → human decision `REVIEWED_CONFIRMED` / `REVIEWED_OVERRIDDEN` / declined → human
commit with typed title confirmation → creates or links a `ResearchProject`. **No project is
created automatically** by discovery, external import or intake.

### Qualification (ROQE)
Assessment states: computed by the deterministic engine (`computed_by = DETERMINISTIC`), then
human review `REVIEWED_CONFIRMED` or `REVIEWED_OVERRIDDEN`. Gates are `PASS` / `FAIL` / `HOLD` /
`INDETERMINATE`; only all-PASS passes. A caller-supplied `merit_score` or `outcome` is refused
422. The LLM never supplies ratings used as computed facts without being labelled.

### Research control (ARCS)
- Charter versions are immutable; a new version is proposed by a human actor and approved by a
  human (`CHARTER_STATES`), never overwritten.
- Iteration outcomes: `CONTINUE`, `REFRAME_MINOR`, `CHANGE_REVIEW_REQUIRED`,
  `HOLD_CRITICAL_EVIDENCE`, `SUFFICIENT_WITH_LIMITATIONS`, `STOP_NO_GO`, `COMPLETED`.
- `CHANGE_REVIEW_REQUIRED` / `REFRAME_MINOR` raise a change request; a material change requires
  human approval before it takes effect.
- When a change is approved, every listed affected output is marked **stale** in
  `stale_output_marks`. Stale outputs are never deleted. A human can clear the mark after
  re-checking (`POST /research-control/stale-outputs/{id}/clear`).

### Legal authority (as-of snapshots)
- Snapshot records as-of date, enactment date, commencement date, commencement source,
  amendments and repeal status.
- Commencement is never inferred from enactment. A missing commencement date stays `UNKNOWN` and
  the in-force state reflects that; repeal/savings are explicit fields.
- Contrary-authority reports capture proposition, authorities (citation, treatment, stance),
  search scope and limitations.

### Publication readiness
- Ten review passes: legal correctness, citation integrity, evidence quality, literature
  coverage, methodology, originality, adversarial review, editorial quality, ethics & authorship,
  rights & confidentiality.
- Pass severities: `CLEAR`, `INFORMATION`, `WARNING`, `BLOCKING`.
- Readiness states: `NOT_READY`, `MAJOR_REVISION`, `MINOR_REVISION`,
  `SUBMISSION_READY_RECOMMENDED`, `HUMAN_APPROVED_FINAL`.
- The machine assessment **never** returns `HUMAN_APPROVED_FINAL`; that state is set only by a
  named human approving a package that is already `SUBMISSION_READY_RECOMMENDED`, with the
  package code as confirmation.

### Portfolio
- Items may be added and verified (`verification_ref`); only verified items are presented as
  verified portfolio records.
- Value estimates carry a type: `ACTUAL`, `CONFIRMED`, `PENDING`, `ESTIMATED`, `HYPOTHETICAL`.
  Realised totals only count actualised types; pipeline is reported separately.

## 3. Stop rules and refusal conditions

| Trigger | System behaviour |
|---|---|
| Machine actor on a human-only endpoint | 403 `approval required` / machine actor refused |
| Caller sends `merit_score` / `outcome` | 422 — scores come from the deterministic engine |
| Any ROQE gate `FAIL`/`HOLD`/`INDETERMINATE` | Candidate fails; merit cannot outweigh a gate |
| Critical criterion rated below 4 | Candidate fails threshold profile |
| Stability below 80% across sensitivity scenarios | Candidate not approved under pilot profile |
| Right `UNKNOWN` or `NOT_ALLOWED` for the action | Action refused (`rights_refused`) at the action point |
| Unsupported bypass method | Method check refuses; bypass techniques are forbidden by name |
| External item without identifier | Refused, not guessed |
| Missing review pass | Readiness `NOT_READY` |
| Restricted-source text in package | Artifact listed `REFUSED_RIGHTS`, never exported |
| Package code mismatch on approval | Refused |
| Offline mode / paid APIs off | Network providers disabled; paid calls blocked |
| Worker crash after side effect | Queue fencing prevents double-apply; run resumes from checkpoint |
| Budget exhausted | Paid spend stops (budget controller estimate → commit → spend) |

## 4. Human-only decisions (never automated)

PyMuPDF/AGPL licence acceptance; paid subscriptions/API keys; vendor entitlements; ethics and
data approvals; charter material changes; destructive migrations; topic qualification and commit;
gate approvals; package final approval; clearing stale marks; verifying claims.
