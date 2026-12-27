# SARRE rights report

Source of truth: `src/legalresearch/source_access/sarrie.py`, served at
`GET /api/v1/source-access/policy` and rendered in `SourceAccessCentre.tsx`.

## 1. Six independent rights dimensions

`read`, `retrieve`, `process`, `tdm`, `retain`, `export`. Each is recorded per source version kind
and none implies another. Rights states: `ALLOWED`, `NOT_ALLOWED`, `CONDITIONAL`, `UNKNOWN`.

**UNKNOWN blocks the action.** Nothing in the system implies a right the record does not grant.

## 2. Eight version kinds

`METADATA`, `ABSTRACT`, `PREPRINT`, `ACCEPTED_MANUSCRIPT`, `VERSION_OF_RECORD`, `CORRECTED`,
`RETRACTED`, `OFFICIAL_LEGAL`. Rights are recorded per version kind, so an accepted manuscript
can be reusable while the publisher's version of record is not.

## 3. Twelve source statuses

`OPEN_FULLTEXT_VERIFIED`, `AUTHORISED_LICENSED_ACCESS`, `USER_SUPPLIED_DOCUMENT`,
`AUTHOR_VERSION_AVAILABLE`, `METADATA_ONLY`, `ABSTRACT_ONLY`, `ACCESS_PENDING`,
`RESTRICTED_ACCESS`, `NOT_LOCATED`, `RIGHTS_REVIEW_REQUIRED`, `CORRECTED`,
`RETRACTED_OR_WITHDRAWN`.

Importance levels: `CRITICAL`, `HIGH`, `CONTEXTUAL`.

## 4. Ten-step access waterfall

| Step | Method | Resulting status | Description |
|---|---|---|---|
| 1 | OPEN_URL_FETCH | OPEN_FULLTEXT_VERIFIED | Fetch an openly reachable full text (publisher OA or repository page) |
| 2 | OA_LOCATION_LOOKUP | OPEN_FULLTEXT_VERIFIED | Look up an open-access location through a free OA-location index (e.g. Unpaywall, OpenAlex) |
| 3 | INSTITUTIONAL_OR_LICENSED | AUTHORISED_LICENSED_ACCESS | Use an institutional or licensed route the user is entitled to (user-mediated) |
| 4 | REPOSITORY | AUTHOR_VERSION_AVAILABLE | Retrieve an author manuscript or preprint from a repository |
| 5 | PROVIDER_API_FULLTEXT | OPEN_FULLTEXT_VERIFIED | Retrieve full text through a free provider API that supplies it (CORE, PMC, arXiv) |
| 6 | PROVIDER_API_ABSTRACT | ABSTRACT_ONLY | Record abstract and metadata through a free provider API |
| 7 | USER_UPLOAD | USER_SUPPLIED_DOCUMENT | Accept a document the researcher supplies, with the rights they state |
| 8 | INTERLIBRARY_OR_AUTHOR_REQUEST | ACCESS_PENDING | Leave a request the researcher may make through their library or to the author |
| 9 | MANUAL_LIBRARY | METADATA_ONLY | Record metadata only and capture the reading manually |
| 10 | RIGHTS_REVIEW | RIGHTS_REVIEW_REQUIRED | Escalate to rights review; the user decides what their licence permits |

Access attempts are recorded with step, method, outcome and techniques (`access_attempts`), so
every route taken is auditable.

## 5. Enforcement at the action point

Every action maps to exactly one dimension (`ACTION_DIMENSION`):

| Dimension | Actions |
|---|---|
| read | `read_metadata`, `view_abstract` |
| retrieve | `retrieve_fulltext`, `download_pdf` |
| process | `extract_text`, `llm_processing`, `translate` |
| tdm | `tdm_analysis`, `embed_index` |
| retain | `retain_copy`, `backup_copy` |
| export | `export_document`, `include_in_package`, `publish_quote_package` |

`POST /source-access/cases/{id}/enforce` evaluates the recorded right for the mapped dimension
and refuses with `rights_refused` when it is `UNKNOWN` or `NOT_ALLOWED` (or a condition is not
met). There is no override flag and no debug bypass.

A package assembly also accepts `rights_blocked_tokens`; any artifact whose content carries a
blocked token is listed as `REFUSED_RIGHTS` in the manifest rather than exported (regression fixed
in `manuscript/publication.py`: refused artifacts are no longer relabelled `NOT_APPLICABLE`).

## 6. Forbidden bypass techniques

Named and refused by the method check:

`proxy_rotation_to_evade_limits`, `captcha_solving`, `captcha_bypass`, `login_bypass`,
`rate_limit_bypass`, `credential_sharing`, `scraping_behind_auth`, `waf_bypass`, `paywall_bypass`,
`robots_ignore`, `session_cookie_injection`.

## 7. Licensing defaults

A small built-in licence map (`_LICENSE_RULES`) seeds rights for well-known open licences
(e.g. CC0, CC-BY variants); anything else starts `UNKNOWN`. The operator is responsible for the
final judgement; the platform never infers a right from mere accessibility.

## 8. UI evidence

`screenshots/09-source-access.png` shows the policy panel with the six dimension pills, the
full-width ten-step waterfall, the enforcement matrix, the bypass list, and the case/rights/
enforcement forms. A wording mismatch found during the browser pass (the form error named
`PROHIBITED` while the engine state is `NOT_ALLOWED`) was corrected to the real vocabulary.

## 9. Lifecycle enforcement and invalidation (LRAI-SEC-007/008, LRAI-TST-007)

Rights are checked where source text is consumed, not only at the policy endpoint:

- **Linking.** `source_access.lifecycle` links a document to an access case via explicit
  `document.meta["source_access_case_id"]`/`source_access_case_ids` or a same-project case whose
  non-empty identifier matches document/source identifiers. A blank identifier never binds a file,
  and a case from another project cannot govern the document.
- **Fail closed on all six dimensions.** `evaluate_case` denies every non-metadata action when the
  case status is restricted/retracted/not-located, and otherwise checks only the action's mapped
  dimension. `CONDITIONAL` is not treated as met; an absent profile is `UNKNOWN` and refuses.
- **Extraction and indexing.** `services/documents.py` refuses `ingest_file` extraction and
  `reextract` when `extract_text` is not ALLOWED (status `BLOCKED_RIGHTS`, no chunks written);
  `search` filters TDM-denied documents; `embed_index`/`tdm_analysis` are refused at the lifecycle
  assertion.
- **Retrieval and LLM transfer.** `get_chunks`/`get_text` enforce `retrieve_fulltext` unless an
  internal caller explicitly opts out for an already-authorised export; `LLMGateway.complete`
  refuses with `BLOCKED` when a linked document denies `llm_processing` (checked before cache).
- **Retention and export.** Document text export asserts `export_document`; manuscript export
  scans the assembled text against restricted-source tokens; package assembly omits restricted
  artifacts and records `REFUSED_RIGHTS`; backup creation refuses while any case has
  `retain != ALLOWED` (read-only SQLite check); project export asserts `export_document` and, with
  uploads, `retain_copy`.
- **Later restriction changes invalidate derived state.** `invalidate_for_case` re-evaluates linked
  documents and stamps `document.meta.rights_state`, `rights_invalidated_at`,
  `index_invalidated_at`/`extraction_rights_blocked` when applicable. `manuscript.rights_refresh`
  re-evaluates project packages after case/rights/attempt mutations and before approval:
  approved packages move to `INVALIDATED_RIGHTS` (approval refused), incomplete packages to
  `ASSEMBLY_INCOMPLETE`, readiness becomes `NOT_READY`, affected manifest entries become
  `REFUSED_RIGHTS`, and restricted artifacts are removed from contents. A later ALL-ALLOWED
  profile can restore search/export but does not silently re-approve an invalidated package.

Regression tests: `tests/test_rights_lifecycle.py` (in the `critical` run-set) covers all six
dimensions independently across search, retrieval, extraction, LLM transfer, retention and export;
UNKNOWN rights before extraction/LLM; restricted status behaviour; and restriction changes after
indexing and after manuscript drafting/package approval. The production wiring changes were made
under LRAI-TST-007 because the lifecycle module and tests alone were not sufficient: the prior
tree did not refuse document export, manuscript text export or LLM calls, and package approval did
not surface later invalidation.

**Guardrail.** A passing scanner (Bandit/Ruff/pip-audit/npm audit) is not evidence of source-rights
enforcement; the evidence for this section is the fail-closed assertions and refusal tests above,
plus source inspection of the call sites.
