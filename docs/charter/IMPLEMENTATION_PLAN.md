# LexResearch AI — Charter Implementation Plan

Source: `LEXRESEARCH_AI_Master_Product_Engineering_Quality_Charter_v1.0` (LRAI-MASTER-CHARTER-001, 17 Dec 2026, 153 pages).
Local copy of the text: `charter-raw.txt` (UTF-8, extracted with `pdftotext -raw`).

## 1. Verified charter inventory

Parsed mechanically by `parse_charter.py` and `parse_requirements.py`; the parsed totals were checked
against the register statistics printed in charter §18.

| Charter claim | Parsed from document | Match |
| --- | --- | --- |
| Total goals | 164 | yes |
| Atomic implementation tasks | 899 | yes |
| P0 / P1 / P2 | 40 / 50 / 74 | yes |
| Proposed goal-level test IDs | 492 | 492 `TC-LRAI-*` references present |
| Source requirements REQ-001..062 | 62 | yes, all mapped, none dangling |
| Work packages | WP-00 .. WP-09 | 21/22/14/21/12/11/22/19/8/14 goals |

Artifacts produced:

- `goal-register.json` — every goal card: title, priority, work package, domain, dependencies,
  source requirements, existing test references, proposed acceptance tests, why, tasks,
  final acceptance objective, guardrail.
- `goal-register.csv` — flat register.
- `requirements-traceability.csv` — REQ-001..062 with mapped goal IDs.
- `goal-status.json` / `goal-status.csv` — per-goal verified status and evidence, maintained by `status.py`.

## 2. Non-negotiable boundaries carried from the charter

Implementation must never violate Part I §3 (principles) and §4 (non-goals):

- No automatic journal submission, editor email, social posting, author signature, source
  purchase, payment or fee transaction.
- No machine approval of a human gate; no promotion of machine verification into human verification.
- No guaranteed originality certificate, acceptance prediction or invented acceptance probability.
- No paywall, login, CAPTCHA, WAF, proxy, rate-limit or access-control circumvention.
- No fabricated interviews, surveys, datasets, statistical findings or citations.
- No unrestricted shell, arbitrary filesystem or unrestricted network for agents.
- No microservices, Redis, Celery, Kubernetes, cloud queue or database replacement without
  measured need and explicit approval.
- Local-first: local storage and local inference are the default; external transfer needs explicit,
  scoped authorisation.

Charter guardrail repeated on every goal card: do not edit the live database, overwrite `.env`,
reset Git state or discard user changes. **The working tree is currently dirty** (152 modified,
64 untracked entries at `b364cad`), so all work is additive and reversible.

## 3. Sequencing

The charter makes WP-00 a hard prerequisite: "WP-00 is mandatory before file-level implementation.
No status is inferred from source documents or demonstration screenshots." Every goal therefore
starts `UNKNOWN` and is classified only against the live repository.

Execution order adopted here:

1. **WP-00 — truth audit and reconciliation** (21 goals). Baseline, disposition register,
   contradiction reconciliation, journey verification, test baseline, traceability register.
2. **WP-01 — P0 execution, security and configuration foundation** (22 goals). Queue, actor
   authority, outbound gateway, secrets, budget, diagnostics, backup/restore, SSRF and
   prompt-injection safeguards.
3. **WP-02 — profile, agents and opportunity intelligence** (14 goals).
4. **WP-03 — integration registry, evidence ingestion and SARRE** (21 goals).
5. **WP-04 — ROQE and qualification benchmark** (12 goals).
6. **WP-05 — Adaptive Research Control System** (11 goals).
7. **WP-06 — methodology, legal authority, evidence and research UX** (22 goals).
8. **WP-07 — manuscript, journal and publication completion** (19 goals).
9. **WP-08 — portfolio, value and research-intelligence improvement** (8 goals).
10. **WP-09 — release hardening, testing, operations and acceptance** (14 goals). Continuous,
    not postponed.

Dependency rules from §17 are binding: WP-01 before autonomy expansion; WP-03 rights checks before
broad full-text acquisition; WP-04 production thresholds only with benchmark evidence and a frozen
assessment snapshot; WP-05 must not replace the durable queue; WP-07 must preserve a neutral master;
WP-08 follows verified outcome records.

## 4. Product-owner decisions blocking specific work packages

Part VII lists 16 decisions the charter refuses to assume. They are recorded here as open owner
actions; implementation of unaffected work continues, and no value is invented in place of a
decision.

| ID | Blocks | Decision needed |
| --- | --- | --- |
| DEC-001 | WP-04 | Which ROQE rubric becomes the production successor |
| DEC-002 | WP-04 | Whether merit threshold 85 stays pilot-only |
| DEC-003 | WP-04 | ECI production threshold and semantics |
| DEC-004 | WP-04 | Ranking-stability/sensitivity threshold |
| DEC-005 | WP-04/UX | Default number of displayed recommendations |
| DEC-006 | WP-01 | Authoritative per-project/per-run/per-call ceilings (paid API stays 0) |
| DEC-007 | WP-03 | Rights-specific retention, indexing, embedding, quotation, export policy |
| DEC-008 | WP-05 | Boundary between minor refinement and material change |
| DEC-009 | WP-05 | Sufficiency dimensions and stop budgets |
| DEC-010 | WP-07 | Confirm three-stage journal selection |
| DEC-011 | WP-08 | Portfolio/value engine timing and value categories |
| DEC-012 | WP-03 | Which research tools may be integrated at all |
| DEC-013 | WP-07/release | PDF extraction dependency licence posture |
| DEC-014 | architecture | Confirm single-user local workstation target |
| DEC-015 | WP-00 | Workspace tab inventory decided by live code |
| DEC-016 | WP-01/WP-09 | Local model baseline and hardware profile |

## 5. Definition of done applied to every goal

Charter §25 is used verbatim as the acceptance checklist: real workflow exists and was inspected;
frontend calls the real backend contract and the backend enforces actor, validation, state, rights,
cost and business rules; canonical data survives refresh, restart and reopen; provenance, locators,
decision history and version lineage intact; all UI states represented; normal, invalid, adversarial,
duplicate, permission and failure/retry tests pass; migration/recovery evidence for schema changes;
security, rights, accessibility and performance reviewed at scope; docs and limitations updated;
evidence attached; QA and product acceptance recorded. Any missing condition keeps the goal at a
partial status rather than verified-working.

Release acceptance (§24) requires five gates: product, engineering, QA, security, release.
Permanent scenarios E2E-01..E2E-06 must pass, including the adverse ones (pre-empted topic,
restricted critical source, material charter change, recovery and restore).

## 6. Current progress

- Charter parsed into a complete, machine-readable goal/task/requirement register (this document,
  section 1).
- WP-00 baseline audit in progress: repository state, backend inventory, frontend/UI inventory,
  test baseline. Results recorded in `WP-00_BASELINE.md` and per-goal evidence in `goal-status.csv`.
