# Publication recommendation report

Status date: 2026-12-13. Covers §9 of the master specification: the transparent eight-factor
fit, the twelve-dimension due diligence, active CFPs, and the rule that a machine may explain a
choice but never make it.

## 1. Where it lives

| Piece | Location |
| --- | --- |
| Deterministic scorer (single source of truth) | `src/legalresearch/journals/discovery.py` (`MATCH_WEIGHTS`, `score_journal`) |
| Best/second/third + due diligence + CFP join | `src/legalresearch/journals/recommendation.py` (`recommend_targets`) |
| Active CFP ranking | `src/legalresearch/cfp/service.py` (`recommend`, `rescore`) |
| HTTP route | `GET /api/v1/projects/{ident}/publication-recommendation` (`api/routes/journals.py`) |
| React UI | `frontend/src/tabs/PublicationTab.tsx` — panel **"Best venue, with its evidence"** |
| Directed-flow gate payload | `src/legalresearch/orchestration/directed.py` (`_open_target_gate`) |

## 2. The eight factors (Python computes, weights sum to 1.0)

| Factor | Weight |
| --- | --- |
| scope_fit | 0.25 |
| topic_contribution_fit | 0.20 |
| method_type_fit | 0.15 |
| audience_fit | 0.10 |
| jurisdiction_fit | 0.10 |
| recent_comparables | 0.10 |
| compliance_fit | 0.05 |
| preferences_fit | 0.05 |

The response reports every factor with its own score and note, and states
`score_basis: "deterministic Python score; a model may explain, never compute or upgrade"`.
Integrity penalties (REJECTED, QUESTIONABLE, suspected hijack) apply after the weighted sum and
cannot be lifted by a score or a model. A blocked venue never appears in `picks`; it appears in
`blocked` with its warnings and `cannot_be_overridden: true`.

## 3. Twelve due-diligence dimensions

`identity`, `issn_registration`, `publisher`, `website`, `editorial_board`, `peer_review`,
`publication_ethics`, `archiving`, `fees`, `author_guidelines`, `ai_policy`, `indexing`.

Each dimension carries `state`, `evidence` and `checked_at`. Allowed states:
`VERIFIED`, `PARTIAL`, `UNVERIFIED`, `INSUFFICIENT`, `DISCONTINUED`, `NO_RECORD`. `NO_RECORD`
is an absence of evidence, not a pass. No acceptance rate, impact factor, review time,
indexing membership or editorial interest is ever invented; the response lists them under
`never_claimed`.

## 4. Active CFPs

`active_cfps` joins the CFP subsystem: open calls ranked by deterministic fit, with deadline,
days remaining, opportunity type, organiser/venue, source name and official URL. The response
carries `cfp_availability_is_not_legitimacy: true` — an open call says nothing about whether a
venue is legitimate, and the UI repeats that sentence under the list.

## 5. The human decision

`human_gate` names `JOURNAL_SELECTION` and states that choosing a target is a named human
decision; the function prepares evidence and a reading order only. The gate payload opened by
the directed flow now embeds the ranked candidates, their rationale, the register names and the
limitations, so the approval inbox shows what the score does **not** establish.

## 6. Read-only semantics (fixed this phase)

The recommendation route used to persist `match_score`/`match_rationale` and CFP match JSON as
a side effect of a GET. On SQLite (single writer) that collided with a live autonomous run and
returned `500 database is locked`. Both read paths now accept `persist=False`:

- `match_to_manuscript(..., persist=False)` scores in memory and returns the rationale in the
  result row;
- `cfp_service.recommend(..., persist=False)` computes matches without flushing.

The GET runs no write; the directed flow still persists ranks via `rank_shortlist`, which is a
write step inside the run's own transaction.

## 7. React UI (added this phase)

The Publication tab now has a recommendation panel above the package builder:

- score for each of best/second/third with integrity state and flags;
- the eight weighted factors and the twelve due-diligence dimensions, each expandable;
- "also considered" and "excluded by the integrity screen" lists;
- active calls for papers with days remaining and official notice links;
- the `never_claimed` list and the human-gate statement.

`npm run typecheck` and `npm run build` pass. The panel's live rendering on the isolated test
instance is recorded in `FINAL_TEST_REPORT.md`.

## 8. Coverage

`tests/test_journals.py`:
- `test_publication_recommendation_uses_eight_factor_score_and_blocks_integrity` — weights,
  blocked venue separation, twelve dimensions, no-record honesty, never-claimed list, human
  gate, `no_submission`.
- `test_recommendation_reports_discontinued_and_missing_records_without_inventing`.

`tests/test_directed_flow.py` — the `JOURNAL_SELECTION` gate payload carries recommendation,
sources, limitations and per-candidate rationale.

`tests/test_cfp.py` — extraction, matching, monitoring and ranking of CFPs.
