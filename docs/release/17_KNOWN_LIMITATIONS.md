# Known limitations

Recorded honestly; each item is either an external dependency, a deferred human decision or a
scope boundary. None is presented as complete in the product.

## External and licensing

1. **Commercial research tools are not API-integrated.** Sider Scholar is
   `UNAVAILABLE_NOT_VERIFIED` (no verified standalone API; scraping not implemented). Consensus,
   Scite, Litmaps require keys/plans; ResearchRabbit, Connected Papers, Mendeley, EndNote are
   manual/import-only; Manupatra, SCC Online, Westlaw, LexisNexis, HeinOnline are
   `USER_ACTION_REQUIRED` (institutional, user-mediated). Fallback is import/export.
2. **Zotero** is loopback-only and disabled by default (`LRP_ENABLE_ZOTERO`); it is not a cloud
   sync client.
3. **PyMuPDF is AGPL** and not shipped by default. PDF export is refused until an operator
   installs the `agpl-pdf` extra after a human licence decision. DOCX/Markdown export is
   unaffected.
4. **No live-network E2E** against third-party providers was run in this pass (opt-in not
   granted). Provider/tool behaviour is verified offline and by contract tests.
5. **Paid APIs / spend** were not exercised; paid features stay blocked unless the owner
   configures keys and budget.

## Platform and deployment

6. **Windows-centric**: desktop launcher and install scripts target Windows 11 with WebView2.
   The Python/React stack is portable, but other OSes are not tested here.
7. **Standalone executable is unsigned**; SmartScreen may prompt. A signed installer is a
   release task, not done.
8. **Single-user trust model**: loopback, one local database, no multi-tenant RBAC. The API-key
   mode is a coarse gate for non-loopback exposure, not an identity system.
9. **SQLite single-writer**: appropriate for one person/small team; concurrency limits are
   documented in performance results.

## Legacy and retained code

10. **Legacy Streamlit dashboard** remains in the tree as a deprecated, optional extra
    (`legacy-ui`). It is removed from default install; deletion of `src/legalresearch/ui/` and
    `tests/test_ui.py` is deferred until parity sign-off.
11. **`pyarrow`** moved to the `legacy-ui` extra along with Streamlit.

## Scope boundaries

12. **Agent roster size**: the API reports 12 agent classes (director + eleven specialists).
    Roles in the brief without a separate prompt-bound class are handled deterministically by
    services and workflow steps. No phantom agent is advertised.
13. **ROQE thresholds are pilot** (`roqe-thresholds-1.0-pilot`, `calibrated: false`): merit 85,
    ECI 80, all gates PASS, critical ≥ 4, stability ≥ 80%. They are not empirically calibrated.
14. **No manuscript submission, editor email or fee payment** is implemented as an automatic
    action by design; gates A06/A07/A08 record human approval only.
15. **LLM output requires human review**: the deterministic fallback is the default; no model is
    required for any workflow step. Agents cannot raise claims to VERIFIED or approve gates.
16. **Browser verification** is screenshot-level in Chromium-based Edge at 1440×1100; other
    browsers, small viewports and screen-reader flows were not manually exercised in this pass.
17. **Existing generated artifacts** (older user-guide PDF, `dist_app` executable) were not
    rebuilt after the frontend navigation changes; rebuild with the commands in README if a new
    binary is needed.

## Verification and continuous integration

18. **One frontend case is timing-dependent on the hosted runner.**
    `frontend/src/pages/EnvironmentConfiguration.test.tsx > validates a candidate value without writing
    it` failed once in twenty hosted `frontend` runs — on the `push` event of `38f412b`, while the
    `pull_request` event of that same commit, **both** events of the next commit (`8269214`), both events of
    `b135cd1` and the run that followed the merge into `main` passed it: five consecutive green jobs after a
    single red one.
    The runner recorded the *unedited* dropdown value
    in the outgoing call, i.e. the click landed before React had committed the change. It does not
    reproduce locally (12 isolated runs, 5 whole-suite runs, 6 runs under competing CPU load), the page
    and the case are unmodified since the repository's first commit, and no assertion was relaxed.
    Until it is made deterministic, the `frontend` job is not trustworthy as a sole merge gate on a
    2-core runner; read it beside its sibling event run. Details:
    `19_CONTINUOUS_INTEGRATION.md` §6.1.
