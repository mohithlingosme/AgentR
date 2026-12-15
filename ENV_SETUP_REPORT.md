# Environment setup report — local AI activation

Written during Phase 2 (local AI activation). Records what was changed in `.env`, what was
verified by execution, what could not be verified on this machine, and what the operator must
still do. **No secret value appears in this file**: credential-bearing variables are reported by
name and by whether they hold a value, never by content.

---

## 1. What the configuration now says

The active file is `C:\Users\mohit\Desktop\agent_r\.env` (gitignored). Every value below is read
back from that file and asserted by `tests/test_local_ai.py`, which loads it with
`Settings(_env_file=...)` rather than restating it.

### Model path — local only

| Variable | Value | Meaning |
|---|---|---|
| `LRP_LLM_BACKEND` | `ollama` | text→model calls go to a local Ollama server |
| `LRP_OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | loopback; nothing leaves the machine |
| `LRP_OLLAMA_MODEL` | `qwen2.5:7b-instruct` | the model the gateway asks for by name |
| `LRP_OLLAMA_TIMEOUT_SECONDS` | `600` | a 7B model on CPU can take minutes |
| `LRP_LLM_MAX_OUTPUT_TOKENS` | `1400` | reply cap |
| `LRP_LLM_TEMPERATURE` | `0.15` | low, because legal text is cited |
| `LRP_AUTO_RUN_LLM_TASKS` | `true` | unattended pipeline steps may consult the model |
| `LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM` | `false` | manuscript text never goes to a hosted endpoint |

The hosted path is configured but **not authorised**: `LRP_OPENAI_COMPATIBLE_BASE_URL`,
`LRP_OPENAI_COMPATIBLE_MODEL` are empty and `LRP_OPENAI_COMPATIBLE_API_KEY` holds no value. With
no base URL and no key, the gateway reports `backend: "none"` for that transport and falls back
to deterministic processing. No hosted model call was made during this phase, and
`tests/test_local_ai.py::no hosted API can be reached` plus the subprocess health check assert
that every URL touched by a verified run is a loopback address.

### Money controls

| Variable | Value |
|---|---|
| `LRP_CURRENCY` | `INR` |
| `LRP_DEFAULT_PROJECT_BUDGET_INR` | `200` |
| `LRP_DEFAULT_PAID_API_BUDGET_INR` | `0` |
| `LRP_ALLOW_PAID_APIS` | `false` |
| `LRP_REQUIRE_APPROVAL_FOR_ANY_PAID_CALL` | `true` |
| `LRP_MAX_SINGLE_PAID_CALL_INR` | `0` |
| `LRP_SPEND_WARNING_THRESHOLD` | `0.8` |

Verified by execution, not by reading the file: a verified roster run against a local endpoint
leaves `budget_max_inr = 200.0`, `budget_spent_inr = 0.0`, `paid_api_approved = False` unchanged,
writes `0` rows to `api_usage`, and writes `LlmCall` rows with `cost_inr = 0.0`.

### Provider switches

Free, keyless scholarly and official sources stay enabled: OpenAlex, Crossref, DOAJ,
Semantic Scholar, arXiv, Internet Archive, SSRN, India Code, e-Gazette, RBI, SEBI, IBBI, MCA,
MeitY, Supreme Court, High Court, EUR-Lex, SGD-UK, MAS. Paid or credential-gated sources stay
off: `LRP_ENABLE_CONSENSUS=false`, `LRP_ENABLE_COURTLISTENER=false`, `LRP_ENABLE_ZOTERO=false`.
`tests/test_providers_scholarly.py::test_registry_contains_no_paid_adapters` asserts the whole
adapter registry contains no `PAID` or `OPTIONAL_PAID` class, so a switch cannot be flipped into
a billable adapter by accident.

## 2. Credentials — nothing invented, nothing overwritten

Every credential-bearing name in the file, and whether it holds a value:

| Variable | Holds a value? | Note |
|---|---|---|
| `LRP_OPENALEX_API_KEY` | no | optional; OpenAlex works without it |
| `LRP_DOAJ_API_KEY` | no | optional |
| `LRP_SEMANTIC_SCHOLAR_API_KEY` | no | optional; higher rate limits if set |
| `LRP_COURTLISTENER_API_TOKEN` | no | provider disabled |
| `LRP_CONSENSUS_API_KEY` | no | provider disabled; paid |
| `LRP_ZOTERO_API_KEY` / `LRP_ZOTERO_CLIENT_SECRET` / `LRP_ZOTERO_ACCESS_TOKEN` | no | provider disabled |
| `LRP_OPENAI_COMPATIBLE_API_KEY` | no | hosted model path not authorised this phase |
| `LRP_RESEARCHER_EMAIL` | no | only a `mailto` in the User-Agent; harmless when empty |
| `LRP_ZOTERO_LIBRARY_ID`, `LRP_ZOTERO_BASE_URL`, `LRP_DB_PASSWORD`, `LRP_SMTP_PASSWORD` | no | not configured |

No key, token, email address, account ID or dummy credential string was created, guessed or
copied in. Pre-existing values in the file were preserved: the phase changed model and budget
settings, not credentials. Secret values never appear in this report, in `logs/`, in the model
call log, or in test output — `scripts/check_local_ai.py` fails its own run if any configured
credential value appears in its report, and `redact_endpoint_text` masks `api_key`,
`authorization`, `token`, `secret`, `password` shaped pairs (including the
`Authorization: Bearer <token>` shape, where the scheme word sits between the colon and the
secret) before an error body is stored.

## 3. Ollama on this machine

Ollama is installed and listening at `http://127.0.0.1:11434`; `qwen2.5:7b-instruct` is
pulled and is the model named by `LRP_OLLAMA_MODEL`. Genuine inference has now been
demonstrated on this workstation in the Phase 17 pilot:

- `S03-problem` returned model-written research questions in 219 s (`LLM_ENRICHED`,
  `fallback_used=false`).
- `S05-originality` obtained a model restatement on top of the deterministic overlap reading.
- `S13-legal-discovery` exceeded the 600 s timeout. Its 46 authority records were produced by
  deterministic classification, the timeout is recorded as a task limitation, and no model
  output was used for that step.

The earlier version of this report recorded Ollama as absent. That check is superseded by the
live calls above. The application still labels every output with its origin (`AI_INFERENCE`,
`MODEL_CACHE_HIT`, `DETERMINISTIC_FALLBACK` or `DETERMINISTIC`) rather than assuming a model
wrote it.

## 4. Corrections made to the execution path

Configuration alone would not have made inference work. Five defects were found by running the
code, and each is now covered by a test:

1. **`gateway._invoke` returned the wrong arity**, so the first successful model reply crashed the
   call site on unpacking. No earlier test reached a successful reply, which is why this survived
   unit testing. Fixed; `tests/test_local_ai.py` now asserts a real reply arrives with token counts.
2. **The cache was consulted before the gate.** With `LRP_AUTO_RUN_LLM_TASKS=false`, an unattended
   step could be handed cached model text while the log claimed no prompt was sent. The scheduling
   check now runs first. Cached answers are still served when a *person* asks for a run.
3. **`Agent.emit` labelled a refused or timed-out call as plain `DETERMINISTIC`**, indistinguishable
   from "no model configured". The agent now remembers its last call and reports the honest
   origin: `AI_INFERENCE`, `MODEL_CACHE_HIT`, `DETERMINISTIC_FALLBACK` or `DETERMINISTIC`.
4. **`rank_candidates` put a Python `set` into the payload** (`existing_question_texts`), which
   cannot be written to a JSON column — the topic step would fail at commit with everything else
   about the run looking healthy. Now a sorted list.
5. **`LRP_ALLOW_UPLOAD_EXTENSIONS` in `.env` crashed startup**: pydantic-settings JSON-decodes a
   tuple field inside the dotenv source, before any validator runs. The field is now annotated
   `NoDecode`, so a plain comma-separated list loads.
6. **A refused connection was reported as a timeout.** `requests.ConnectTimeout` subclasses
   `Timeout`, so "nothing is listening on 127.0.0.1:11434" would have told the researcher to raise
   `LRP_OLLAMA_TIMEOUT_SECONDS` — the wrong knob. Connection failures now report `UNREACHABLE`
   with the `ollama serve` hint; a genuine read timeout still reports `TIMEOUT`.

`LRP_AUTO_RUN_LLM_TASKS` was also audited as §6 requires. It is not redundant: it governs
*unattended* execution (pipeline steps, scheduler) and deliberately does not refuse a run a
person started from the API, the CLI, or the health check. Both halves are tested.

## 5. Health check

`scripts/check_local_ai.py` is the operator-facing verification. Windows:

```powershell
cd C:\Users\mohit\Desktop\agent_r
python scripts\check_local_ai.py
```

It reads the real `.env`, then reports — each line `PASS`, `WARN`, `FAIL` or `INFO`: the settings
in force; whether the endpoint answers `/api/tags`; whether the configured model is installed
(naming the exact `ollama pull` command when it is not); a **successful inference** against an
inert prompt (`Reply with exactly: LOCAL AI READY` — no research content, no manuscript text);
whether a JSON-shaped request returns parsable JSON; whether a 1 ms timeout is reported as a
timeout rather than an answer; which model name the provider answered with; that no hosted API
was reached (every URL the process touched is recorded and checked to be loopback); that
`LRP_AUTO_RUN_LLM_TASKS=false` is respected; that a real agent run through the app's own code
produces model-derived output; and that no configured credential value appears in the report.
Nothing is written to the project database, and `logs/model_calls.log` never receives prompt text.

Exit codes: `0` local inference works, `1` the app is configured but this machine is missing the
runtime or the model, `2` the configuration or a safety gate is wrong.

Run against the loopback stub, the script exits `0` and prints the inference token counts; run
against this machine's real (absent) endpoint, it exits `1` and prints the two commands to fix it
— both behaviours are asserted by tests.

## 6. Test evidence

`tests/test_local_ai.py` — 48 tests, all passing, all offline, no provider reached:

| Area | Count | What it proves |
|---|---|---|
| `.env` and settings | 7 | every mandated value loads from the real file; money controls; no variable names a setting that does not exist; no duplicate keys; comma-form extension list; `.env.example` ships no model |
| transport | 13 | reply + token counts; payload contract (model/system/stream/options); installed-model check; timeout; refused connection; unreachable; empty; malformed body; prose-instead-of-JSON retried once; fenced and repaired JSON; no-silent-success |
| cache | 2 | a prompt is sent once for identical text |
| gates | 7 | `LRP_AUTO_RUN_LLM_TASKS` both halves; cached answer is not a back-door; offline mode sends nothing and serves cache; hosted backend refused; manuscript text blocked |
| money, approvals, secrets | 6 | budget untouched; zero `ApiUsage`; no gate opened, closed or self-approved; nothing self-verified; error bodies redacted |
| observability | 9 | model log distinguishes `AI_INFERENCE` / `DETERMINISTIC_FALLBACK`; roster `origin` per agent; invented record codes fenced; one agent's failure does not stop the roster |
| health script | 4 | run as a subprocess against a real HTTP server: passes, blocks an uninstalled model by naming the pull command, sends nothing in offline mode, and prints no secret |

Full-suite results and the exact passed/failed/skipped/xfail counts are in `CHANGELOG.md` under
Phase 2. `pytest tests` needs no `.env` and no network; the suite neutralises `LRP_*` from the
shell and the project dotenv at collection time, so a developer's local settings cannot decide
what a test asserts.

## 7. Remaining actions for the operator

1. Install Ollama: <https://ollama.com/download/windows> (or `winget install Ollama.Ollama`).
   On a 16 GB CPU-only machine, run `ollama serve` and keep the model resident:
   `OLLAMA_KEEP_ALIVE=30m`.
2. Pull the configured model, sized for 16 GB:
   `ollama pull qwen2.5:7b-instruct` (~4.7 GB).
   If that proves too slow to be usable on CPU, say so and change `LRP_OLLAMA_MODEL` explicitly
   — the application will not silently substitute a different model, and `check_local_ai.py`
   fails loudly when the name in the settings does not match a model the server reports.
3. Re-run `python scripts\check_local_ai.py` and expect exit code `0` with a line reporting the
   model name Ollama answered with.
4. Optional, when needed: set `LRP_RESEARCHER_EMAIL` for the Crossref polite pool; set a
   `LRP_*_API_KEY` for a free tier with higher limits; enable `LRP_ENABLE_ZOTERO` to read your own
   library. Each of these is a credential you supply — this phase did not create any.

Not authorised by this phase, and still requiring an explicit operator decision: any hosted model
endpoint, any paid provider, and any change to the INR 200 ceiling or the INR 0 paid-API default.
