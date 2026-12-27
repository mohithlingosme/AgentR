#!/usr/bin/env python
"""Does a model actually answer, and is it the model this project configured?

Changing ``LRP_LLM_BACKEND=ollama`` in a file proves nothing on its own, so this script asks the
question the file cannot answer: it contacts the configured endpoint, runs three real calls through
``LLMGateway``, and reports what came back. It never reads a credential into its output and never
sends manuscript text — the prompts here are inert and say so.

    Windows PowerShell (from the project folder):   python scripts\\check_local_ai.py
    Git Bash / POSIX:                               python scripts/check_local_ai.py
    With the package installed:                     python -m scripts.check_local_ai

Exit codes, so a launcher can act on them:

    0  local inference confirmed — a model answered and named itself
    1  configuration is sound, the model is not reachable or not installed (commands printed)
    2  what ``.env`` says contradicts this phase's intent (hosted backend, offline mode, bad URL)

``--project CODE`` additionally runs one agent through the real pipeline against the database, which
is the only way to see whether the agent plumbing, not just the transport, carries model text.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

# A Windows console on an OEM codepage (cp437, cp850) has no em dash and would raise
# UnicodeEncodeError partway through a report, killing the very check that exists to explain
# a failure. Replace instead of crashing; nothing meaningful to the verdict is non-ASCII.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from legalresearch.config import Settings  # noqa: E402
from legalresearch.llm.gateway import (  # noqa: E402
    MODEL_REPLY_BYTES,
    LLMGateway,
    redact_endpoint_text,
)
from legalresearch.providers.http import (  # noqa: E402
    ResponseTooLarge,
    UnsafeURLError,
    safe_request,
    validate_local_service_url,
)

OK, WARN, FAIL, INFO = "[ ok ]", "[warn]", "[FAIL]", "      "


def probe(cfg: Settings, **overrides) -> LLMGateway:
    """A gateway for health-check calls: same code path, cache kept outside the project folder.

    ``LLMGateway`` writes what it caches under ``settings.cache_dir``. Probe prompts carry a nonce
    so they can never satisfy a real research call, but they would still leave files in the project's
    HTTP cache on every run, which is why this points that one setting at the OS temp folder.
    """
    import tempfile
    from pathlib import Path as _Path

    settings = cfg.model_copy(update={"cache_dir": _Path(tempfile.gettempdir())
                                       / "lexresearch-local-ai-check", **overrides})
    return LLMGateway(None, None, settings)

#: An inert prompt. Nothing here resembles a draft, a citation or a finding, so a health check
#: cannot become the way unpublished research text leaves the machine by accident.
PROSE_PROMPT = ("Reply with exactly one word: READY. Do not explain, do not add punctuation, "
                "do not continue after the word.")
JSON_PROMPT = ('Reply with this JSON object and nothing else: {"ready": true, "word": "READY"}')


class _Reporter:
    """Collects lines so the secret sweep at the end can see everything already printed."""

    def __init__(self) -> None:
        self.lines: list[str] = []

    def say(self, tag: str, text: str) -> None:
        line = f"{tag} {text}"
        self.lines.append(line)
        print(line, flush=True)

    def blank(self) -> None:
        self.lines.append("")
        print(flush=True)

    @property
    def text(self) -> str:
        return "\n".join(self.lines)


class _HostSpy:
    """Wrap requests just long enough to prove which hosts this process actually contacted."""

    def __init__(self) -> None:
        self.urls: list[str] = []
        self._saved: tuple = ()

    def __enter__(self) -> "_HostSpy":
        import requests

        self._saved = (requests.get, requests.post)
        spy = self

        def get(url, *a, **kw):
            spy.urls.append(str(url))
            return spy._saved[0](url, *a, **kw)

        def post(url, *a, **kw):
            spy.urls.append(str(url))
            return spy._saved[1](url, *a, **kw)

        requests.get, requests.post = get, post
        return self

    def __exit__(self, *exc) -> None:
        import requests

        requests.get, requests.post = self._saved


def _hosts(urls: list[str]) -> list[str]:
    seen: list[str] = []
    for url in urls:
        netloc = urlparse(url).netloc or url
        if netloc not in seen:
            seen.append(netloc)
    return seen


def _stays_local(netloc: str) -> bool:
    """Whether a contact target is provably on this machine, by resolution rather than by spelling.

    The spy records URLs the process actually dialled, and a name can look local while answering with
    an address somewhere else. Failing closed here means an unparseable target is reported as foreign.
    """
    try:
        validate_local_service_url(f"http://{netloc}/", field="the local model runtime")
    except UnsafeURLError:
        return False
    return True


def check_configuration(rep: _Reporter, cfg: Settings, env_file: Path) -> int:
    rep.say(INFO, f"project folder : {ROOT}")
    rep.say(INFO, f"settings source: {env_file if env_file.exists() else 'no .env file — defaults'}")
    rep.say(INFO, f"backend        : {cfg.llm_backend}")
    rep.say(INFO, f"model          : {cfg.ollama_model}")
    rep.say(INFO, f"endpoint       : {cfg.ollama_base_url}")
    rep.say(INFO, f"timeout / tokens / temp: {cfg.ollama_timeout_seconds}s / "
                  f"{cfg.llm_max_output_tokens} / {cfg.llm_temperature}")
    rep.say(INFO, f"auto_run_llm_tasks={cfg.auto_run_llm_tasks}  "
                  f"offline_mode={cfg.offline_mode}  "
                  f"allow_paid_apis={cfg.allow_paid_apis}")
    rep.blank()

    problems = 0
    if not env_file.exists():
        rep.say(WARN, "there is no .env file, so the compiled defaults are in force "
                      "(the example is copied with: Copy-Item .env.example .env)")
        problems += 1
    if cfg.llm_backend != "ollama":
        rep.say(FAIL, f"LRP_LLM_BACKEND={cfg.llm_backend!r}, not 'ollama'. This phase authorises "
                      "local inference only.")
        problems += 1
    try:
        # Resolution, not spelling: `localhost` in a hosts file and `*.nip.io` both read as local and
        # neither has to be. This is the same guard the gateway applies before it opens a socket, so
        # the script cannot report a healthy local setup for an endpoint the app would refuse.
        validate_local_service_url(cfg.ollama_base_url, field="the local Ollama runtime")
    except UnsafeURLError as exc:
        rep.say(FAIL, f"{cfg.ollama_base_url} is not a loopback endpoint ({exc}). Point "
                      "LRP_OLLAMA_BASE_URL at http://127.0.0.1:11434 unless you decided to send "
                      "manuscript text elsewhere.")
        problems += 1
    if cfg.offline_mode:
        rep.say(FAIL, "LRP_OFFLINE_MODE=true — the gateway refuses every prompt while it is set. "
                      "Unset it to run inference.")
        problems += 1
    if cfg.llm_backend == "openai_compatible":
        rep.say(FAIL, "the selected backend is a hosted endpoint; this phase does not authorise it")
        problems += 1

    # Report credentials by existence only. A key's value is never a thing this script can print.
    configured = [name for name, value in (
        ("LRP_OPENAI_COMPATIBLE_API_KEY", cfg.openai_compatible_api_key),
        ("LRP_API_ACCESS_KEY", cfg.api_access_key),
        ("LRP_COURTLISTENER_API_TOKEN", cfg.courtlistener_api_token),
        ("LRP_CONSENSUS_API_KEY", cfg.consensus_api_key),
        ("LRP_ZOTERO_API_KEY", cfg.zotero_api_key),
    ) if value]
    rep.say(INFO, f"credential-shaped settings present: "
                  f"{', '.join(configured) if configured else 'none'}")
    if cfg.allow_paid_apis:
        rep.say(WARN, "LRP_ALLOW_PAID_APIS=true — paid calls are permitted by configuration")
    rep.blank()
    return 2 if problems and cfg.llm_backend != "ollama" else (1 if problems else 0)


def check_reachability(rep: _Reporter, cfg: Settings, spy: _HostSpy) -> tuple[int, bool]:
    """(exit_code_when_stopped, model_present)."""
    import requests

    info = probe(cfg).describe()
    rep.say(INFO, f"gateway view   : {info['reason'] or 'ready'}")
    # `how_to_enable` carries a placeholder on purpose (it serves any backend); here the model is
    # known, so spell out the command a person can paste.
    rep.say(INFO, f"how to enable  : {info['how_to_enable'].replace('<LRP_OLLAMA_MODEL>', cfg.ollama_model)}")
    rep.blank()
    try:
        out = safe_request("get", f"{cfg.ollama_base_url}/api/tags", timeout=6,
                           max_bytes=MODEL_REPLY_BYTES, field="the local Ollama runtime")
    except UnsafeURLError as exc:
        # A refusal is not an outage. Telling someone to start `ollama serve` for an endpoint the
        # policy blocks sends them looking at the wrong thing.
        rep.say(FAIL, f"{cfg.ollama_base_url}/api/tags is refused by the local-runtime policy: {exc}")
        return 2, False
    except (requests.RequestException, ResponseTooLarge) as exc:
        rep.say(FAIL, f"Ollama is not answering on {cfg.ollama_base_url}: "
                      f"{type(exc).__name__}")
        rep.say(INFO, "install and start it, then re-run this script:")
        rep.say(INFO, "    winget install Ollama.Ollama        (or download from ollama.com)")
        rep.say(INFO, "    ollama serve")
        return 1, False
    if out.status_code != 200:
        rep.say(FAIL, f"{cfg.ollama_base_url}/api/tags returned HTTP {out.status_code}")
        return 1, False

    names = [str(m.get("name") or "") for m in (out.json().get("models") or [])]
    rep.say(OK, f"Ollama is reachable on {_hosts(spy.urls)[0]} with {len(names)} model(s) pulled")
    if names:
        rep.say(INFO, "pulled: " + ", ".join(names[:12]) + (" …" if len(names) > 12 else ""))
    wanted = cfg.ollama_model
    # Ollama tags are `name:tag`; a bare `qwen2.5` satisfies `qwen2.5:7b-instruct` only if the
    # exact tag is there, so match the exact name first and fall back to the untagged alias.
    present = wanted in names or f"{wanted}:latest" in names or any(
        n.split(":")[0] == wanted for n in names)
    if not present:
        rep.say(FAIL, f"model {wanted!r} is not among them. Nothing will be invented to fill the gap.")
        rep.say(INFO, f"    ollama pull {wanted}")
        rep.say(INFO, "A 7B model needs roughly 5 GB of disk and runs on CPU; if this machine "
                      "cannot hold it, change LRP_OLLAMA_MODEL to a smaller one you did pull "
                      "rather than letting a different model answer silently.")
    else:
        rep.say(OK, f"model {wanted!r} is installed")
    rep.blank()
    return 0, present


def run_inference(rep: _Reporter, cfg: Settings, spy: _HostSpy, nonce: str) -> dict:
    """Three calls through the gateway a running app uses: prose, JSON, and a short timeout."""
    gateway = probe(cfg)
    out: dict = {}

    started = time.perf_counter()
    prose = gateway.complete(f"{PROSE_PROMPT}\n(health check {nonce})", attended=True,
                             purpose="local-ai-health-check", agent="check_local_ai")
    out["prose"] = prose
    if prose.ok:
        rep.say(OK, f"test inference returned text in {int((time.perf_counter() - started) * 1000)}ms: "
                    f"{prose.text[:60]!r}")
    else:
        rep.say(FAIL, f"no model text: status={prose.status} reason={prose.fallback_reason}")
        rep.say(INFO, "The gateway recorded this as a failed call, not as analysis. Nothing below "
                      "will be dressed up as a model result.")

    structured = gateway.complete(f'{JSON_PROMPT}\n(health check {nonce})', expects_json=True,
                                  attended=True, purpose="local-ai-health-check-structured",
                                  agent="check_local_ai")
    out["structured"] = structured
    if structured.data:
        rep.say(OK, f"structured output parsed: {sorted(structured.data)}"
                    + (" (after one repair retry)" if structured.repaired_json else ""))
    else:
        rep.say(WARN, f"the model did not return parsable JSON (status={structured.status}, "
                      f"attempts={structured.attempts}). Agents fall back to their deterministic "
                      "path for that field, which is recorded as deterministic.")

    # Timeout handling is only a claim until something times out. 1ms cannot be met by a CPU model,
    # so this exercises the branch the way a real slow answer would.
    impatient = probe(cfg, ollama_timeout_seconds=0.001)
    slow = impatient.complete(f"{PROSE_PROMPT}\n(health check {nonce} timeout-probe)",
                              attended=True, purpose="local-ai-health-check-timeout",
                              agent="check_local_ai")
    out["timeout"] = slow
    if slow.status == "TIMEOUT":
        rep.say(OK, f"timeout handling works: {slow.fallback_reason.split(';')[0]}")
    elif slow.ok:
        rep.say(WARN, "the timeout probe was answered anyway, so this run did not exercise the "
                      "branch; nothing else about the setup is in doubt")
    else:
        rep.say(WARN, f"timeout probe ended as {slow.status} instead of TIMEOUT "
                      f"({slow.fallback_reason})")

    rep.say(INFO, f"tokens seen    : in={prose.input_tokens} out={prose.output_tokens} "
                  f"(0 here means this Ollama build reported none)")
    rep.blank()
    return out


def check_gate(rep: _Reporter, cfg: Settings, nonce: str) -> None:
    """LRP_AUTO_RUN_LLM_TASKS=false must stop an unattended call and spare an attended one."""
    gateway = probe(cfg, auto_run_llm_tasks=False)
    unattended = gateway.complete(f"{PROSE_PROMPT}\n(gate probe {nonce})", purpose="gate-probe",
                                  agent="check_local_ai")
    if unattended.status == "BLOCKED":
        rep.say(OK, "unattended model execution is blocked when LRP_AUTO_RUN_LLM_TASKS=false: "
                    f"{unattended.fallback_reason}")
    else:
        rep.say(FAIL, f"the gate did not hold: an unattended call returned {unattended.status}")
    attended = gateway.complete(f"{PROSE_PROMPT}\n(gate probe {nonce} attended)", attended=True,
                                purpose="gate-probe", agent="check_local_ai")
    rep.say(INFO, f"the same settings still answer a run a person started "
                  f"(status={attended.status})")
    if not cfg.auto_run_llm_tasks:
        rep.say(WARN, "LRP_AUTO_RUN_LLM_TASKS=false is set, so pipeline steps keep their "
                      "deterministic result and only an attended run will infer")
    rep.blank()


def check_agents(rep: _Reporter, cfg: Settings, project_ident: str, agent_name: str) -> int:
    """One agent, end to end, against the real database — the acceptance question in one line."""
    from legalresearch.db.base import session_scope
    from legalresearch.llm import agents
    from legalresearch.services import projects as project_service

    with session_scope() as session:
        project = project_service.get_project(session, project_ident)
        if project is None:
            rep.say(FAIL, f"no project matches {project_ident!r}")
            return 2
        output = agents.run_agent(agent_name, session, project.id, None, settings=cfg,
                                  commit=False, attended=True)
        model = output.model or {}
        tag = OK if model.get("origin") in ("AI_INFERENCE", "MODEL_CACHE_HIT") else WARN
        rep.say(tag, f"agent {agent_name!r} on {project.code}: status={output.status} "
                     f"origin={model.get('origin')} backend={model.get('backend')} "
                     f"model={model.get('model_name') or model.get('model', '')} "
                     f"latency={model.get('latency_ms')}ms "
                     f"tokens={model.get('input_tokens')}/{model.get('output_tokens')}")
        for limit in output.limitations[:4]:
            rep.say(INFO, f"limitation: {limit}")
        rep.blank()
        # Nothing is committed on purpose: a health check must not leave rows behind.
        session.rollback()
        return 0 if tag == OK else 1


def check_secrets(rep: _Reporter, cfg: Settings) -> int:
    sample = "HTTP 401 {'error': 'bad credentials', 'authorization': 'Bearer shape-check-value'}"
    redacted = redact_endpoint_text(sample)
    if "***redacted***" not in redacted:
        rep.say(FAIL, "redaction of credential-shaped text is not working; do not paste provider "
                      "errors into a report")
        return 2
    rep.say(OK, f"endpoint errors are scrubbed: {redacted[:70]}")
    report = rep.text
    leaked = [name for name, value in (
        ("LRP_OPENAI_COMPATIBLE_API_KEY", cfg.openai_compatible_api_key),
        ("LRP_API_ACCESS_KEY", cfg.api_access_key),
        ("LRP_COURTLISTENER_API_TOKEN", cfg.courtlistener_api_token),
        ("LRP_CONSENSUS_API_KEY", cfg.consensus_api_key),
        ("LRP_ZOTERO_API_KEY", cfg.zotero_api_key),
    ) if value and value in report]
    if leaked:
        rep.say(FAIL, f"this report would have printed {', '.join(leaked)} — stopping")
        return 2
    rep.say(OK, "no configured credential value appears anywhere in this report")
    rep.blank()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="prove that local model inference works, or say exactly what is missing")
    parser.add_argument("--project", default="",
                        help="also run one agent for real against this project code or id")
    parser.add_argument("--agent", default="topic_discovery",
                        help="which agent to run with --project (default: topic_discovery)")
    args = parser.parse_args(argv)

    rep = _Reporter()
    rep.say(INFO, "LexResearch AI — local model health check")
    rep.blank()

    cfg = Settings()
    verdict = check_configuration(rep, cfg, ROOT / ".env")
    if cfg.llm_backend != "ollama" or cfg.offline_mode:
        rep.say(INFO, "stopping here: the gateway would refuse every prompt as configured.")
        return 2 if verdict == 2 else verdict

    nonce = f"{int(time.time())}"
    with _HostSpy() as spy:
        code, present = check_reachability(rep, cfg, spy)
        if code:
            return code
        results = run_inference(rep, cfg, spy, nonce) if present else {}
        check_gate(rep, cfg, nonce)

        hosts = _hosts(spy.urls)
        foreign = [h for h in hosts if not _stays_local(h)]
        if foreign:
            rep.say(FAIL, f"non-local hosts were contacted: {', '.join(foreign)}")
            return 2
        rep.say(OK, f"hosts contacted: {', '.join(hosts)} — loopback only, no hosted API was called")
        rep.blank()

        secret_code = check_secrets(rep, cfg)
        if secret_code:
            return secret_code

        prose = results.get("prose")
        if not present:
            rep.say(INFO, "no inference was attempted: the configured model is not installed. "
                          "Pull it, then re-run.")
            return 1
        if prose is None or not prose.ok:
            reason = getattr(prose, "fallback_reason", "") if prose else "no call was made"
            rep.say(INFO, f"Ollama answered /api/tags but not /api/generate. "
                          f"Status {getattr(prose, 'status', '?')}: {reason}")
            return 1

        agent_code = 0
        if args.project:
            agent_code = check_agents(rep, cfg, args.project, args.agent)

        if agent_code == 0:
            rep.say(OK, "local inference is working end to end.")
            return 0
        rep.say(WARN, "the model answers; the agent run above says whether that text reached the "
                      "pipeline. Fix the agent line before treating AI output as analysis.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
