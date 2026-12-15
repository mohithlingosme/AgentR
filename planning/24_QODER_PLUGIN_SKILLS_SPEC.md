# 24 — Qoder Plugin and Skills Specification

**Status:** design only. Nothing in this document has been installed, generated, or enabled.
**Date:** 2026-12-13
**Applies to:** LexResearch AI v1.3.0 repository (`C:\Users\mohit\Desktop\agent_r`)
**Related:** `23_RUNTIME_PLUGIN_SPEC.md` (in-app plugin loader — a different mechanism),
`40_PRIORISED_BACKLOG.md`, `FINAL_QODER_IMPLEMENTATION_PROMPT.md`

---

## 1. Purpose and hard boundary

This file specifies the **development-time Qoder extension set** used by engineers and
reviewers while changing LexResearch AI. It does not specify runtime behaviour of the
product, and it does not extend the product for end users.

| | Qoder extension (this file) | Runtime plugin (`23_RUNTIME_PLUGIN_SPEC.md`) |
| --- | --- | --- |
| Who loads it | Qoder CLI / Qoder Desktop | LexResearch AI process at startup |
| Where it lives | `.qoder/`, `.qoder-plugin/` in the repo | `<data-dir>/plugins/<id>/` |
| Format | `SKILL.md`, agent `.md`, command `.md`, hooks JSON | `plugin.json` manifest + Python entrypoint |
| Ships in the .exe | **No** | Yes (first-party loader only in v1) |
| Can approve gates / spend money | **No** | **No** (forbidden by 23) |
| Can change research records | Only by editing source, reviewed as a diff | Only through declared, reviewed write tables |
| Owner | Engineering | Operator, after explicit install |

A Qoder Skill is a prompt package with optional scripts. It has no privileged access to the
running application, its database, or its approval records. Any command a skill runs is an
ordinary shell command subject to the same permission prompts as a human-typed command.

**Consequence:** no Qoder skill may be described as a product feature. The product must remain
fully usable with `.qoder/` deleted.

---

## 2. Observed repository state

| Fact | Evidence |
| --- | --- |
| No `.qoder/` directory exists | directory listing of repo root, 2026-12-13 |
| No `AGENTS.md` / `CLAUDE.md` at root | directory listing, 2026-12-13 |
| Python test command is `pytest` with `pythonpath = ["src"]` | `pyproject.toml` `[tool.pytest.ini_options]` |
| Frontend scripts are `npm run dev`, `build`, `typecheck` | `frontend/package.json` |
| Baseline is 679 collected / 677 passed / 2 xfailed | `CURRENT_TEST_BASELINE.md` |
| Packaging targets a Windows onefile build | `build_exe/`, `packaging/`, `desktop/` |
| Repo is not a git repository | environment fact, 2026-12-13 |

The "not a git repository" fact matters: hooks and skills that assume `git diff` must degrade
gracefully or not be used. The proposed hooks below use no git commands.

---

## 3. Verified Qoder extension facts (official docs, accessed 2026-12-13)

| Topic | Verified detail | Source |
| --- | --- | --- |
| Plugin manifest path | `.qoder-plugin/plugin.json`; must **not** be at repository root; `name` is the only required field | `docs.qoder.com/cli/plugins-reference` |
| Plugin optional fields | `version`, `displayName`, `description`, `author`, `homepage`, `repository`, `license`, `keywords`, `dependencies` | same |
| Plugin component fields | `commands`, `agents`, `skills`, `outputStyles`, `workflowsPath`/`workflowsPaths`, `hooks`, `mcpServers`, `settings` | same |
| Plugin conventional dirs | `commands/`, `agents/`, `skills/<skill>/SKILL.md`, `hooks/hooks.json`, `output-styles/`, `workflows/`, `bin/`, `.mcp.json` | same |
| Skill locations | project `.qoder/skills/<skill>/SKILL.md`; user `~/.qoder/skills/<skill>/SKILL.md`; user overrides project of the same name | `docs.qoder.com/cli/Skills` |
| Skill frontmatter | `name` (lowercase letters/digits/hyphens, ≤64) and `description` (≤1024) are required | same |
| Skill states | on, name-only, user-invocable-only, off; `disable-model-invocation`, `user-invocable` supported | same |
| Skill reload | `/skills reload` | same |
| Agent locations | project `.qoder/agents/*.md`; user `~/.qoder/agents/*.md`; priority Built-in < User < Project < Plugin < Flag | `docs.qoder.com/cli/subagent` |
| Agent frontmatter | `name` and `description` required; optional `tools`, `disallowedTools`, `permissionMode`, `model`, `maxTurns`, `timeoutMins`, `color`, `skills`, `isolation: worktree`, `background`, `initialPrompt`, `hooks` | same |
| Plugin-shipped agents | hooks, `mcpServers`, and `permissionMode` are removed from plugin agents for safety | same |
| Command locations | project `.qoder/commands/<name>.md`; user `~/.qoder/commands/<name>.md`; user overrides project | `docs.qoder.com/cli/commands` |
| Command frontmatter | `description` required; `name` is display-only; invocation name comes from the file path | same |
| Command namespacing | subdirectories use `:` — `commands/lex/audit.md` → `/lex:audit` | same |
| Command/skill collision | a directory containing `SKILL.md` is registered as one command and sibling `.md` files are ignored | same |
| Hook settings | `~/.qoder/settings.json`, `.qoder/settings.json`, `.qoder/settings.local.json` | `docs.qoder.com/cli/hooks-reference` |
| Hook events | `PreToolUse`, `PostToolUse`, `PostToolUseFailure`, `PermissionRequest`, `Stop`, `SessionStart`, `UserPromptSubmit`, `QueryEnd`, `SessionEnd`, `SubagentStart`, `SubagentStop`, `TaskCreated`, `TaskCompleted`, `FileChanged` | same |
| Hook types | `command`, `http`, `prompt`, `agent` | same |
| Command hook fields | `command`, `args`, `shell`, `timeout`, `statusMessage`, `if`, `env`, `async` | same |
| Hook blocking | exit code `2` rejects; JSON `hookSpecificOutput.permissionDecision` = `deny` / `ask` / `allow`; `PreToolUse` may rewrite `updatedInput` | same |
| Hook path variable | `${QODER_PROJECT_DIR}` | same |

Unverified or not fetched: marketplace publishing, signing, dependency resolution semantics, and
Windows-specific hook shell behaviour. Do not claim those work; test them first (§11).

---

## 4. Canonical layout (single source of truth)

The repository copy is canonical. A distributable plugin, if ever needed, is **generated**
from it rather than hand-maintained, so there is exactly one editable copy of each skill.

```
agent_r/
├── AGENTS.md                          # root project memory: commands, guardrails, map
└── .qoder/
    ├── settings.json                  # hooks (committed; no local secrets)
    ├── settings.local.json            # developer-local overrides (git-ignored if git later added)
    ├── skills/
    │   ├── lexresearch-audit/SKILL.md
    │   ├── lexresearch-migration/SKILL.md
    │   ├── lexresearch-provider/SKILL.md
    │   ├── lexresearch-manuscript/SKILL.md
    │   ├── lexresearch-gate/SKILL.md
    │   ├── lexresearch-e2e/SKILL.md
    │   └── lexresearch-release/SKILL.md
    ├── agents/
    │   ├── lex-auditor.md
    │   ├── lex-worker-reviewer.md
    │   └── lex-claim-verifier.md
    ├── commands/
    │   └── lex/
    │       ├── audit.md
    │       ├── verify.md
    │       ├── provider.md
    │       └── migrate.md
    └── hooks/
        ├── guard_bash.py
        └── scan_secret_write.py
```

Rules that follow from the verified facts:

1. **No `SKILL.md` inside `.qoder/commands/`.** It would turn the directory into a single
   command and silently disable the sibling command files.
2. Skill directory names are lowercase-hyphenated and match frontmatter `name`.
3. `.qoder/` is development-only. It must be excluded from the wheel, sdist, PyInstaller
   onefile build, and the installed desktop payload. Verify against `build_exe/` and
   `packaging/` in the acceptance step.
4. No generated plugin tree is committed until the generator itself is reviewed.

Optional distributable package (later, not now):

```
.qoder-plugin/
├── plugin.json            # { "name": "lexresearch-dev", "skills": "./skills", ... }
├── skills/                # copied from .qoder/skills by scripts/build_qoder_plugin.py
├── agents/                # copied; permissionMode/hooks intentionally omitted
└── commands/              # copied unchanged
```

The generator must fail if the source and output diverge, so the copy cannot drift.

---

## 5. Root `AGENTS.md` contract

Qoder reads `AGENTS.md` as project memory. It is the cheapest guardrail in this set and should
land first (backlog QD-01). Required content, no more:

- one-paragraph product description and the "local-first, offline-capable, human-approved"
  invariant;
- exact commands: `pytest`, `ruff check src tests`, `npm --prefix frontend run typecheck`,
  `npm --prefix frontend run build`, and how to start the API + SPA for manual checks;
- the data directory and that it must never be deleted, reset, or reseeded;
- the additive-migration rule and a pointer to `db/migrations.py`;
- the approval rule: no machine approval of `ApprovalGate`, no spend without operator action;
- the credential rule: placeholders only, never real keys, never echo `.env`;
- file map: `src/legalresearch/{api,orchestration,providers,db,services,domain}`,
  `frontend/src`, `tests`, `planning`;
- "read `planning/` before proposing architectural change".

Keep it under ~120 lines so it stays in context.

---

## 6. Skills

All skills are **advisory + read-only by default**. A skill may run tests, linters, dry-run
APIs, and inspect the database read-only. It may not start a workflow run, resolve a gate,
approve spend, publish, or mutate `%LOCALAPPDATA%\LexResearch AI` unless the human explicitly
asks in that turn.

Common frontmatter pattern:

```yaml
---
name: lexresearch-audit
description: Audit a LexResearch AI subsystem against planning/ evidence. Use when asked whether a feature, route, agent, provider or workflow step actually works, or to refresh the feature matrix. Read-only; never edits source or runs migrations.
---
```

### 6.1 `lexresearch-audit`

**Use when:** verifying a claim of working functionality; refreshing `planning/02` or `05`;
reviewing a diff for scope creep against the planning docs.

**Procedure**
1. Read `planning/01_REPOSITORY_AUDIT.md` classification legend.
2. Locate the implementation: route in `api/routes/`, service in `services/`, handler in
   `orchestration/engine.py`, model in `db/models_*.py`.
3. Locate at least one test in `tests/` that exercises the same path; quote the test name.
4. Classify as verified / partial / disconnected / mocked / broken / missing / not tested.
5. Report the exact `path:line` for the implementation and the test, or state "no test found".

**Refusals**
- Must not infer working status from a class, route, screen, agent or test name alone.
- Must not mark a finding verified without reading both the call site and a passing test.
- Must not edit files unless the human asks for a fix in the same turn.

**Output schema:** table with `Finding | Class | Implementation evidence | Test evidence |
Gap | Confidence`, then a short "what would prove this" list.

### 6.2 `lexresearch-migration`

**Use when:** adding a model, planning schema v5/v6, or diagnosing drift.

**Procedure**
1. Read `db/migrations.py` and confirm the version ledger and `assert_additive` guard.
2. Run `python -m legalresearch migrate --dry-run` (or the equivalent CLI/API call — verify
   the exact flag in `cli.py` before using it) and record output.
3. Produce the DDL for review. Every statement must start with `CREATE TABLE`, `CREATE INDEX`,
   `CREATE UNIQUE INDEX`, or `ALTER TABLE ... ADD COLUMN`.
4. Confirm `_column_sync` would add new columns and `repair()` would recreate lost objects.

**Refusals**
- Never run `migrate` with apply against a populated database during a planning/audit turn.
- Never propose `DROP`, `RENAME`, `TRUNCATE`, `DELETE`, `UPDATE`, table rebuild, or
  `CREATE TABLE ... AS SELECT`.
- Never copy or print the live database file. Use a backup copy if inspection is required.

### 6.3 `lexresearch-provider`

**Use when:** adding or repairing a discovery adapter, or refreshing
`planning/04_PROVIDER_INVENTORY.csv`.

**Procedure**
1. Read `providers/base.py`, `providers/registry.py`, `providers/http.py`.
2. Confirm the adapter is `CostClass.FREE` / `FREE_KEY_REQUIRED` / `LOCAL`; paid adapters are
   refused at registry import.
3. Probe only the source's documented official endpoint, once, with a descriptive
   User-Agent and no credentials. Record HTTP status, content type, date, and a one-line
   body signature.
4. Map the response into `NormalizedRecord` via `make_record`; add a fixture-based test.
5. Update the provider CSV with observed facts separated from recommendations.

**Refusals**
- No scraping, no HTML-screen parsing where an API exists, no robots/captcha bypass, no
  rotating user agents, no bulk crawling.
- No paid endpoint calls. No key in a URL, log, or committed file.
- A probe is evidence, not a licence: note the source's terms URL.

### 6.4 `lexresearch-manuscript`

**Use when:** touching DOCX/PDF export, citation styles, footnotes, or completeness checks.

**Procedure**
1. Read the export service and `tests/test_citations.py`, `test_manuscript_completeness.py`.
2. Never fabricate a citation, pinpoint, judgment, provision, or quotation. If a record is
   missing, emit an explicit `UNVERIFIED` marker and fail the readiness gate.
3. Verify any new citation data against a stored `ResearchSource` row; no invented DOI.
4. Check that AI-generated text is never labelled human-verified.

**Refusals**
- No machine approval of a gate; no auto-submission; no editor contact; no payment.
- No manuscript text leaves the machine unless the human explicitly authorises it.

### 6.5 `lexresearch-gate`

**Use when:** reviewing anything that touches approvals, autonomy, or spend.

**Procedure**
1. Read `planning/12_AUTONOMY_GATE_MATRIX.md` and enumerate the `ApprovalGate` values touched.
2. Confirm the code path raises `ApprovalRequired` rather than self-approving.
3. Confirm `CostController` still blocks paid calls and the ₹200/paper ceiling holds.
4. Confirm a human actor is recorded on any decision (no synthetic approver).

**Refusals**
- It may never write an approval row, call an approve endpoint, or set a gate to approved,
  even in a test fixture labelled demo, without the human asking for that exact change.
- It must not weaken `halt_on_block`, budget, or offline defaults as a "fix".

### 6.6 `lexresearch-e2e`

**Use when:** asked whether the app actually runs on Windows end-to-end.

**Procedure**
1. Start API and SPA with documented commands; use the in-app or external browser only with
   the human's approval.
2. Exercise: create project → run pipeline → stop at first gate → verify `WAITING_APPROVAL`
   is visible → approve as a human → resume → export.
3. Record screenshots or console evidence. Distinguish "not run" from "passed".
4. Check the offline mode path (`LRP_OFFLINE_MODE=1`) refuses network calls.

**Refusals**
- No production-readiness claim from a single happy-path run.
- No claim about journal indexing or UGC-CARE status; that requires external verification.

### 6.7 `lexresearch-release`

**Use when:** preparing a version bump or an installer.

**Procedure**
1. Run the full gate: `pytest`, `ruff check src tests`, frontend `typecheck` + `build`.
2. Run `pytest --run-network` only if the human approves live calls; otherwise record
   "network tests not run".
3. Verify the test count against `CURRENT_TEST_BASELINE.md`; a drop needs an explanation.
4. Build the onefile exe; install on a clean Windows user profile; verify data directory
   creation, backup-before-migration, and uninstall-does-not-delete-data.
5. Record code-signing status honestly; unsigned is a known limitation, not a pass.

**Refusals**
- No "production ready" claim without the clean-machine install actually performed.
- No silent version-number change; `pyproject.toml`, `frontend/package.json`, and changelog
  must agree.

---

## 7. Subagents

Subagents are useful where context isolation matters. They are **review-only** and return
findings; they do not implement.

| File | Name | Tools | Purpose | Why isolated |
| --- | --- | --- | --- | --- |
| `.qoder/agents/lex-auditor.md` | `lex-auditor` | read-only: `Read`, `Grep`, `Glob`, `Bash` (read-only commands) | audit one subsystem against `planning/` | keeps large file reads out of the main thread |
| `.qoder/agents/lex-worker-reviewer.md` | `lex-worker-reviewer` | read-only | review queue/lease/claim changes for atomicity and Windows behaviour | requires holding many files at once |
| `.qoder/agents/lex-claim-verifier.md` | `lex-claim-verifier` | read-only + `WebFetch` | check whether a doc/README claim is supported by code and tests | separates claim-checking from fixing |

Example frontmatter (project-level, so full field set is available):

```yaml
---
name: lex-auditor
description: Use to audit one LexResearch AI subsystem and return classified findings with file:line and test evidence. Read-only; never edits source, runs workflows, or resolves approvals.
tools: Read, Grep, Glob, Bash
permissionMode: plan
maxTurns: 40
---
```

Do **not** give a subagent `permissionMode: bypassPermissions` or `dontAsk`. Do not let a
subagent write files. Do not use background subagents for gate or spend review, where a human
should see the reasoning inline.

If agents are ever shipped inside the plugin, remember the verified rule: plugin agents lose
`hooks`, `mcpServers`, and `permissionMode`. That is acceptable for read-only reviewers and
is another reason not to put privileged automation in a plugin agent.

---

## 8. Commands

Commands are thin entry points that point at a skill and state the refusal boundary. Files
live under `.qoder/commands/lex/` and are invoked as `/lex:audit`, etc.

| Command | File | Behaviour |
| --- | --- | --- |
| `/lex:audit <area>` | `audit.md` | load `lexresearch-audit`, audit the named area, output the classified table |
| `/lex:verify` | `verify.md` | run `pytest`, `ruff`, frontend `typecheck`/`build`; report counts and failures only |
| `/lex:provider <id>` | `provider.md` | load `lexresearch-provider`, probe one documented endpoint, update CSV proposal |
| `/lex:migrate` | `migrate.md` | load `lexresearch-migration`, produce additive DDL + dry-run output for review |

Example:

```markdown
---
name: lex:migrate
description: Plan an additive LexResearch AI schema change. Reads db/migrations.py, produces guarded DDL, and runs a dry run. Never applies a migration to a populated database.
---

Load the `lexresearch-migration` skill and follow it exactly for: $ARGUMENTS

Stop after producing the DDL and dry-run output. Ask the human before applying anything.
```

(Confirm argument placeholder syntax against `docs.qoder.com/cli/commands` before writing the
files; the fetched page documents frontmatter and path naming but not a placeholder token.)

---

## 9. Hooks

Two hooks only, both narrow, both fail with a readable message. Hooks are guardrails against
accidents, not a security boundary.

### 9.1 `PreToolUse` — destructive database commands

Matcher: `Bash`. Script: `.qoder/hooks/guard_bash.py`.

Deny when the command contains, case-insensitively:

- `DROP TABLE`, `DROP INDEX`, `TRUNCATE`, `ALTER TABLE ... RENAME`, `PRAGMA ... = DELETE`
- `git reset --hard`, `git clean -fd`, `git checkout -- .` (repo may become git later)
- `rm -rf` / `Remove-Item -Recurse -Force` targeting the LexResearch data directory
  (`%LOCALAPPDATA%\LexResearch AI`) or the repo `data/` folder
- `del /s /q` against those paths

Return JSON with `hookSpecificOutput.permissionDecision = "deny"` and a reason naming the
additive-migration policy. Exit code `2` is the fallback.

Explicitly **not** denied: running tests, `pytest`, `ruff`, `npm`, `sqlite3` read-only
queries, `python -m legalresearch status`, dry runs. Over-blocking trains people to bypass.

### 9.2 `PreToolUse` — secret-shaped writes

Matcher: `Write|Edit`. Script: `.qoder/hooks/scan_secret_write.py`.

Read the proposed content from the hook payload, deny on high-confidence patterns only:

- `sk-[A-Za-z0-9]{20,}`, `AKIA[0-9A-Z]{16}`, `ghp_[A-Za-z0-9]{36}`
- `-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----`
- assignments like `(api_key|secret|token|password)\s*=\s*["'][^"']{16,}["']` **excluding**
  obvious placeholders (`YOUR_KEY`, `changeme`, `<...>`, `test-`, `dummy`, `xxx`).

It must not scan or print `.env` contents. If a match is in a test fixture that needs a
fake key, the fixture must use a clearly fake value.

Do not add hooks that auto-run the full test suite on every edit; the baseline suite takes
~136 s and would make the session unusable. Test execution stays an explicit command.

### 9.3 Hook file sketch

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "command": "python",
            "args": ["${QODER_PROJECT_DIR}/.qoder/hooks/guard_bash.py"],
            "timeout": 10,
            "statusMessage": "Checking for destructive database commands"
          }
        ]
      },
      {
        "matcher": "Write|Edit",
        "hooks": [
          {
            "type": "command",
            "command": "python",
            "args": ["${QODER_PROJECT_DIR}/.qoder/hooks/scan_secret_write.py"],
            "timeout": 10,
            "statusMessage": "Scanning write for secret-shaped values"
          }
        ]
      }
    ]
  }
}
```

The exact envelope key for hooks in `settings.json` (top-level `hooks`) and the payload shape
passed to the script must be verified on the installed Qoder version before enabling. Write
the scripts to tolerate an unknown payload by exiting `0` (allow) with no output, so a bad
payload never bricks the session.

---

## 10. Security rules for the extension set

1. No credentials, tokens, or `.env` values in any committed skill, agent, command, hook, or
   example. Placeholders only.
2. No skill may print `.env`, the database, manuscript bodies, or provider response bodies in
   full. Summaries and hashes only.
3. No skill may call a paid API, approve spend, approve a gate, publish, or contact an editor.
4. No skill may install packages. Dependency changes are a human-reviewed diff.
5. Provider probes are one request to a documented endpoint, no scraping, no rate-limit
   evasion.
6. Hooks are accident guards; the real enforcement stays in product code
   (`assert_additive`, registry cost assertion, `ApprovalRequired`, `CostController`).
7. The extension set is excluded from the shipped build; verify this in CI/release.

---

## 11. Validation and acceptance

Development-time checks:

- `/skills` lists all seven skills; `/skills reload` picks up edits.
- `/agents` lists the three project agents with `plan` permission, no bypass mode.
- `/commands` lists the `/lex:*` commands and their descriptions.
- Hook scripts unit-tested directly with sample payloads: destructive command → deny;
  benign `pytest` → allow; fake-key fixture → allow; real-shaped key → deny.
- Deleting `.qoder/` leaves `pytest`, the app, and the build unaffected.

Acceptance criteria:

| # | Criterion | Evidence |
| --- | --- | --- |
| QD-A1 | Skills load in Qoder and are discoverable by name | `/skills` output |
| QD-A2 | No skill can resolve a gate or spend money | code review of every skill, no approve/spend command present |
| QD-A3 | Hooks deny a destructive DB command and allow tests | passed/failed hook script tests |
| QD-A4 | Secret scan blocks a planted fake-real key and ignores placeholders | fixture tests |
| QD-A5 | `.qoder/` absent from wheel/sdist/onefile payload | archive listing |
| QD-A6 | No secret-shaped string in the extension tree | scan + manual review |
| QD-A7 | Commands do not collide with skills | no `SKILL.md` under `commands/`; `/commands` shows all four |
| QD-A8 | Docs distinguish Qoder extensions from runtime plugins | `AGENTS.md` and `24` both state it |

---

## 12. Backlog (IDs stable for `40_PRIORISED_BACKLOG.md`)

| ID | Priority | Item | Depends on | Effort |
| --- | --- | --- | --- | --- |
| QD-01 | P0 | Root `AGENTS.md` with commands, guardrails, file map | — | 2 h |
| QD-02 | P0 | `.qoder/hooks/` two guard scripts + tests | QD-01 | 4 h |
| QD-03 | P1 | `.qoder/settings.json` wire-up; verify payload on installed version | QD-02 | 2 h |
| QD-04 | P1 | `lexresearch-audit`, `lexresearch-gate`, `lexresearch-migration` skills | QD-01 | 6 h |
| QD-05 | P1 | `lexresearch-provider`, `lexresearch-manuscript`, `lexresearch-e2e`, `lexresearch-release` skills | QD-04 | 8 h |
| QD-06 | P2 | Three read-only subagents | QD-04 | 3 h |
| QD-07 | P2 | Four `/lex:*` commands | QD-04 | 2 h |
| QD-08 | P2 | Optional plugin generator `scripts/build_qoder_plugin.py` + drift check | QD-04, QD-06 | 4 h |
| QD-09 | P2 | Build-time assertion that `.qoder/` is excluded from artifacts | QD-08 | 2 h |

Do not begin with the plugin package. Skills and the two hooks deliver most of the value and
carry the least risk.

---

## 13. Non-goals

- No marketplace publication, signing, or auto-update of a Qoder plugin.
- No Qoder MCP server exposing the LexResearch database or API to the assistant.
- No skill that runs the 47-step workflow, approves gates, or spends money.
- No skill that installs Python/npm packages or edits dependencies.
- No duplication of product logic in prompts: skills point at source files and tests.

---

## 14. Sources

All accessed 2026-12-13:

- Qoder plugin reference — `https://docs.qoder.com/cli/plugins-reference`
- Qoder Skills — `https://docs.qoder.com/cli/Skills`
- Qoder subagents — `https://docs.qoder.com/cli/subagent`
- Qoder hooks — `https://docs.qoder.com/cli/hooks-reference`
- Qoder commands — `https://docs.qoder.com/cli/commands`

Repository evidence: `pyproject.toml`, `frontend/package.json`, `CURRENT_TEST_BASELINE.md`,
`src/legalresearch/db/migrations.py`, `src/legalresearch/providers/registry.py`,
`src/legalresearch/orchestration/engine.py`, and the repo root listing.
