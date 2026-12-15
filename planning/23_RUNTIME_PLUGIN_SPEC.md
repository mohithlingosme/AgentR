# 23 — Runtime Plugin Specification (inside LexResearch AI)

**This document is not about Qoder extensions.** Section 24 covers development-time skills, agents and commands. A runtime plugin runs inside LexResearch AI on the operator's machine; a Qoder extension runs in the IDE and never ships with the product.

**Release position:** ship the *contract* and *first-party loader* only. Do not install or enable unreviewed third-party plugins. The default installation has zero external plugins and behaves exactly as it does today.

---

## 1. Why a plugin boundary at all

Today, adding a source or a handler means editing a Python tuple or importing a module:

- providers: `_ADAPTER_TYPES` in [registry.py:34-51](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/providers/registry.py#L34-L51), with an import-time assertion that no paid adapter is registered;
- handlers: `@register_handler("S01-scope")` decorators in [handlers.py](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/handlers.py), with dispatch via `HANDLERS` at [engine.py:39-50](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/orchestration/engine.py#L39-L50).

That is appropriate for first-party code. It is unsafe as a general extension point because a plugin could:

- issue paid or unrestricted network calls;
- mark claims verified, approve gates, or write citations that do not exist;
- delete or rewrite sources, manuscripts or evidence;
- run at import time before any policy check.

The spec therefore narrows what a plugin can be, and proves the narrowing with tests rather than promises.

---

## 2. Extension points

| Kind | What it adds | V1 status | Trust |
|---|---|---|---|
| `provider` | a source adapter implementing the read-only discovery contract | supported | reviewed, local |
| `export_template` | CSL style, DOCX reference template, citation locale | supported | declarative only |
| `import_format` | RIS/BibTeX/Zotero mapping | supported | declarative + parser |
| `prompt_pack` | versioned prompts for existing agents | supported, disabled by default | reviewed |
| `agent` | a new analytical agent | developer mode only | high risk |
| `step_handler` | a new workflow step | **not supported in v1** | highest risk |
| `ui_tab` | a new frontend route | not supported | build-time only |

**Hard rule:** no plugin may add a `HUMAN_APPROVAL` step, change gate semantics, alter the budget, or write verification state. Those are core invariants, not extension points.

---

## 3. Package layout

```
<data-dir>/plugins/<plugin-id>/
  plugin.json
  LICENSE
  README.md
  provider.py            # only for kind=provider
  templates/             # only for export_template/import_format
  prompts/               # only for prompt_pack
  tests/                 # optional; never executed at runtime
```

Plugins are installed by the operator from a local folder or a locally supplied archive, after explicit confirmation. There is **no auto-download, no marketplace fetch, and no remote code execution** in v1.

A future marketplace may exist, but it must not be part of this release.

---

## 4. Manifest

`plugin.json`, all fields required unless marked optional:

```json
{
  "schema_version": 1,
  "id": "org.example.indiacode-extra",
  "name": "India Code extra endpoints",
  "version": "0.1.0",
  "plugin_api": "1.x",
  "kind": "provider",
  "entrypoint": "provider.py:Adapter",
  "description": "Adds a read-only adapter for a documented public endpoint.",
  "author": "Example Org",
  "license": "MIT",
  "homepage": "https://example.org/plugin",
  "checksum_sha256": "<sha256 of the archive or directory tree>",
  "capabilities": ["keyword_search"],
  "cost_class": "FREE",
  "requires_network": true,
  "requires_key": false,
  "permissions": {
    "network_hosts": ["indiacode.gov.in"],
    "read_tables": [],
    "write_tables": [],
    "filesystem": "none"
  },
  "min_app_version": "1.3.0",
  "max_app_version": "2.x"
}
```

Validation rules:

- `id` matches `^[a-z0-9]+(\.[a-z0-9-]+)+$` and is unique;
- `kind` is in the supported set;
- `cost_class` must be in `{FREE, FREE_KEY_REQUIRED, LOCAL}`; **`PAID` and `OPTIONAL_PAID` are rejected**, mirroring the registry assertion;
- `requires_network` must be `true` for any provider that fetches; a provider that claims `false` and opens a socket is a policy violation;
- `permissions.write_tables` must be empty for v1; a provider returns records, core code persists them;
- `checksum_sha256` must match the installed bytes;
- `plugin_api` major must equal the host's supported major.

Unknown fields are rejected, not ignored, so a typo cannot silently disable a restriction.

---

## 5. Provider contract for plugins

A plugin provider must satisfy the existing `ProviderAdapter` interface ([base.py:134-256](file:///C:/Users/mohit/Desktop/agent_r/src/legalresearch/providers/base.py#L134-L256)):

- subclass `ProviderAdapter`;
- implement `search(http, request) -> SearchResponse`;
- use the injected `HttpGateway` (never `requests` directly);
- return `NormalizedRecord` values via `make_record`;
- set honest `access`, `full_text_status`, `peer_reviewed` and `access_limitations`;
- declare capabilities truthfully;
- never raise on a malformed upstream record (use `records(...)`);
- never write to the database.

The host wraps plugin adapters in a `GuardedAdapter` that:

1. denies any URL whose host is not in `permissions.network_hosts`;
2. forces `cost_class` to the manifest value and rejects a mismatch;
3. caps records per call and response bytes;
4. records `api_usage` against the plugin id;
5. converts an uncaught exception into `SearchResponse(status="ERROR")` without killing the sweep.

This wrapper is the security boundary. Python cannot sandbox in-process code, so a malicious plugin can still do damage; that is why v1 only loads reviewed, checksum-pinned plugins and why `network_hosts` is enforced at the single `HttpGateway` choke point.

---

## 6. Lifecycle

```
install (local path) → validate manifest + checksum → show permissions → operator enables
→ load at next start → health probe (optional, free endpoints only)
→ use → disable → uninstall (leaves data, removes code)
```

| Action | Rule |
|---|---|
| install | explicit confirmation; never automatic on update |
| enable | per project or global; default off |
| load | at process start only; a running process never hot-loads code |
| failure | plugin marked `ERROR`; core continues; no retry loop |
| uninstall | code removed; records produced by it remain and are labelled with the provider id |
| upgrade | checksum changes require re-confirmation |
| audit | install/enable/disable events written to `audit_logs` |

---

## 7. Permissions and policy

| Capability | Provider plugin | Export template | Prompt pack |
|---|---|---|---|
| network | only listed hosts, via gateway | none | none |
| read DB | none (receives a request) | read manuscript payload | receipt of prompt inputs |
| write DB | none | none | none |
| filesystem | none | read template directory | none |
| paid calls | forbidden | forbidden | forbidden |
| gate changes | forbidden | forbidden | forbidden |
| verification writes | forbidden | forbidden | forbidden |

A plugin that needs a key uses an environment variable named in the manifest (`api_key_env`), never a value in `plugin.json`. The manifest stores only the variable name. The credential rule applies to plugins exactly as it applies to core code.

---

## 8. Isolation and failure model

- Load in a try/except; one bad plugin cannot prevent app start.
- Execute provider calls inside the existing HTTP timeout and request ceiling.
- Never import a plugin during migration or startup schema work.
- If a plugin's entrypoint raises at import, quarantine it and record the error; do not retry on every request.
- Provide a "safe mode" start that loads no plugins, for recovery.
- Log plugin id on every call and record it in `api_usage.provider`.

A subprocess isolation mode is a possible future enhancement, not part of v1. It would require a stable IPC contract and is not justified by current demand.

---

## 9. Versioning

- `plugin_api` uses `MAJOR.MINOR`; host accepts the same major and any minor ≤ host's.
- A breaking change to `ProviderAdapter` increments the major and requires a migration note.
- Plugin output schemas (`NormalizedRecord`) are versioned by field addition only; removing a field is breaking.
- Manifest `schema_version` is independent and starts at 1.

---

## 10. Tests required

| Test | Asserts |
|---|---|
| manifest validation | missing/unknown field rejected |
| paid class rejected | `PAID` manifest cannot load |
| host allowlist | adapter request to an unlisted host is refused |
| direct `requests` use | lint/AST test forbids it in plugin modules |
| checksum mismatch | install refused |
| malformed record | sweep continues, error surfaced |
| bad plugin import | app starts, plugin quarantined |
| safe mode | no plugins loaded |
| export template | unknown template rejected; built-in styles unaffected |
| uninstall | code gone, existing sources readable |
| permission display | operator sees hosts before enabling |

---

## 11. Backlog items

| ID | Priority | Current state | Exact change | Depends | Risk | Test | Acceptance | Effort | Migration |
|---|---|---|---|---|---|---|---|---|---|
| P-01 | P1 | hard-coded registries | manifest schema + validator + loader (no UI install) | — | medium | manifest tests | invalid manifests rejected | 4 d | none |
| P-02 | P1 | no host allowlist | `GuardedAdapter` over `HttpGateway` | P-01, security URL validation | medium | host denial test | unlisted host refused | 3 d | none |
| P-03 | P1 | no plugin audit | install/enable/disable audit events | P-01 | low | audit test | events present | 1 d | none |
| P-04 | P2 | no export templates | load CSL/template from plugin dir | P-01 | low | export test | template used by id | 2 d | none |
| P-05 | P2 | no prompt packs | versioned prompt directory loaded by agent registry | P-01 | medium | prompt test | version recorded in `llm_calls` | 3 d | none |
| P-06 | P2 | no safe mode | `LRP_DISABLE_PLUGINS=1` | P-01 | low | startup test | app starts without plugins | 0.5 d | none |
| P-07 | P2 | no install UI | operator panel listing permissions | P-01 | low | E2E | enable requires confirmation | 2 d | none |

**Do not** build a marketplace, a plugin signing service, or in-app code download in this release. Those require a security program that does not exist yet.

---

## 12. Explicit non-goals

- plugin-provided agents that can approve, verify or submit;
- plugin-defined paid providers;
- plugin access to manuscript text by default;
- plugin installation without a checksum;
- silent updates;
- running plugin tests at install time as a substitute for review.
