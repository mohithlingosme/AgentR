# Architecture — the local-first modular monolith

Charter references: LRAI-ENG-001 (TASK-01/03/05/06), REQ-053, REQ-049
Measured from: `src/legalresearch` at 229 Python modules, 2026-12-17
Enforced by: `scripts/check_architecture.py` → `tests/test_architecture.py`

Reproduce every number in this file with:

```bash
python scripts/check_architecture.py --report   # the measured shape
python scripts/check_architecture.py            # the rules, exit 1 on a violation
```

---

## 1. What the system is

One process, one SQLite file, no external service required to run research. The FastAPI app and the
Streamlit screens are two doors onto the same `services` layer; the CLI is a third. There is no
broker, no cache, no object store and no second database, and the charter requires that to stay true
until an evidenced need is approved. That is not a limitation being tolerated — for a product whose
core promise is that confidential research material does not leave the researcher's machine, a single
process with a single file is the architecture that makes the promise checkable.

`providers/` is the only door to the network for scholarly APIs, and every call through it passes the
SSRF guard, the rate limit, the offline switch and the cost ledger. REQ-053 says "every outbound call
uses HttpGateway/approved equivalent"; `check_transport` is that sentence written as a static check.

## 2. Layers and allowed dependency directions

The direction is always downward. A lower layer must not know a higher one exists.

| Layer | Packages | May import | Must never import |
|---|---|---|---|
| Primitives | `config`, `cancellation`, `deadline.py` | stdlib only | anything internal |
| Domain | `domain` (`enums`, `normalise`, `timeutils`, `gates`) | stdlib only | every other package, and every third-party module |
| Storage | `db` (`base`, `models`, `migrations`, `engine`) | primitives, domain | services, api, ui, llm, orchestration |
| Accounting | `cost` | primitives, domain, db | api, services, ui |
| External access | `providers` | primitives, domain, db, cost | api, services, ui, orchestration, llm |
| Feature modules | `evidence`, `citation`, `legal`, `journals`, `cfp`, `manuscript`, `literature`, `originality`, `graph`, `extraction`, `opportunities`, `qualification`, `source_access`, `research_control`, `portfolio`, `research_tools`, `planning` | everything below them | api, ui |
| Application | `services` | everything below it | api, ui |
| Orchestration | `orchestration`, `llm`, `scheduler`, `ops`, `samples` | everything below them | api, ui |
| Doors | `api` (FastAPI), `ui` (Streamlit) | anything, downward only | each other |

`api` and `ui` do not import each other in either direction, and nothing outside `ui` imports `ui`.
Those four facts are what make it possible to retire the Streamlit interface — which is the plan in
WP-04 — without touching a business rule, and to run a full research cycle from the CLI with no
server loaded.

### Change made while writing this

`services/approval_packet.py` imported `GATE_EFFECTS` from `api/routes/approvals.py` inside a
function, because the description of what an approval gate does had been written in the route module.
That made the application layer depend on the transport, and it was the only edge pointing at `api`
from below. The table moved to `domain/gates.py` — it is product semantics, not HTTP — and the route,
the packet builder and the two tests that read it now import it from there.

## 3. Bounded modules

Charter TASK-LRAI-ENG-001-03 names the modules it wants and asks that existing equivalents be kept
where sound. All eleven have a home; none needs a new package.

| Charter module | Lives in | Notes |
|---|---|---|
| opportunities | `opportunities/` | scoring and intake; `qualification/` and `research_control/` both reach into it, and it reaches back into `research_control` — the one mutual pair that is a true cycle between two peers |
| qualification | `qualification/` | downward-only, clean |
| source access | `source_access/` | downward-only, clean |
| research control | `research_control/` | budget/stage authority |
| methods | `planning/` + `orchestration/` | **no `methods/` package exists and none should be created.** The protocol, the stage plan and the gates are `planning/`; their execution is `orchestration/`. A third name for the same rules is how duplicate rules appear. |
| legal | `legal/` | citation-of-authority logic, `as_of` dating, provider calls |
| evidence | `evidence/` (+ `citation/`, `graph/`) | the ledger, verification state, citation graph |
| journals | `journals/` (+ `cfp/`) | discovery, shortlist, fit, submissions |
| manuscript | `manuscript/` | assembly, export, completeness |
| portfolio | `portfolio/` | researcher-level view across projects |
| configuration | `config/` + `services/environment_config.py`, `services/capabilities.py` | settings read in `config/`, allowlisted editing in `services/` (LRAI-CFG-002 governs the settings page) |

## 4. Recorded debt, and why it is recorded rather than fixed

The measured graph contains one strongly connected component spanning 17 packages. That is the
honest headline: this is a modular monolith in structure and intent, not yet in import discipline.
Fixing it is the substance of LRAI-ENG-007 and the WP-01 refactor, and it is deliberately not done by
rewriting 229 modules in one pass — the charter's own acceptance line for this goal is that existing
behaviour stays covered by regression tests.

What is done here is to stop it getting worse, with two ratchets.

**Mutual pairs** — nine exist. A new one means two modules now must be understood, tested and
migrated together, so `check_mutual_pairs` fails on any pair outside this list:

`evidence↔services`, `journals↔services`, `legal↔services`, `opportunities↔research_control`,
`ops↔scheduler`, `ops↔services`, `orchestration↔planning`, `orchestration↔services`,
`planning↔services`

Six of nine involve `services`. That is the shape to unwind first: the application layer currently
calls up into feature modules (`planning`, `journals`, `extraction`) at the same time as they call
down into it, so neither side can be understood alone.

**Import ceilings** — edges that are real debt and may only shrink:

| Edge | Count now | Ceiling | Debt |
|---|---|---|---|
| `api → db` | 37 | 37 | routes query SQLAlchemy directly instead of calling a service (TASK-04) |
| `ui → db` | 48 | 48 | the legacy screens read tables directly; scheduled to disappear with WP-04 |
| `llm → db` | 10 | 10 | agents open sessions rather than receiving records |
| `orchestration → db` | 6 | 6 | the engine reads storage as well as calling services |

The runner prints a note whenever a count falls below its ceiling, so the frozen number shrinks with
the debt instead of going stale.

**Transport exceptions** — four files reach the network outside `providers/`, each pinned with the
reason it is not a bypass: `llm/gateway.py` and `ops/diagnostics.py` probe the local model runtime
and return early in offline mode; `research_tools/registry.py` refuses any host that is not loopback;
`services/queue.py` uses `socket.gethostname()` to build a worker identity string. A new exception
has to be written down with a reason, in the same commit that adds the call.

## 5. No new infrastructure without an evidenced need

`check_infra` rejects an import of a task queue, message broker, external cache, object store or RPC
framework, and rejects the same names appearing as a requirement in `pyproject.toml` or
`requirements.txt`. The list is the one the charter implies (TASK-LRAI-ENG-001-05): celery, dramatiq,
huey, arq, kombu, pika, kafka, nats, redis, pymemcache, minio, boto3, grpc, thrift, consul,
kubernetes, docker.

The run queue in `services/queue.py` and the scheduler in `scheduler/` are SQLite tables polled by a
thread in this process. They are sufficient for a single-user local desktop install. Adding a broker
would not make research better; it would make the promise in §1 harder to verify.

## 6. Adding a rule here

Rules are only worth having if they pass on the tree as it stands. To add one: measure first
(`--report` prints the edges), then either move the code so the rule holds, or record the current
count as a ceiling with the task that will remove it. A check that fails on day one is not a guard —
it is the reason someone turns the suite off.
