#!/usr/bin/env python
"""Prove that the configured hosted (OpenAI-compatible) model actually answers.

``check_local_ai.py`` guards the on-device path. This script is its hosted counterpart: it loads
``.env``, refuses anything that would be dishonest or unsafe, runs two inert prompts through the
real ``LLMGateway``, and reports what came back. The prompts cannot carry a draft, a citation or a
finding, and the key is never printed.

A health check has no approval record, so this script only runs an endpoint the operator declared
free (``LRP_OPENAI_COMPATIBLE_FREE_TIER=true``). A paid endpoint cannot be charged from here; use
the application, where approvals and the cost ledger are recorded.

    python scripts/check_web_ai.py

Exit codes:

    0  a model answered both prompts
    1  the configuration is sound but the endpoint did not answer
    2  the configuration refuses the check (wrong backend, missing key, paid-only endpoint, ...)
"""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

from legalresearch.config import Settings  # noqa: E402
from legalresearch.llm.gateway import LLMGateway  # noqa: E402
from legalresearch.providers.http import (  # noqa: E402
    UnsafeURLError,
    validate_outbound_url,
)

OK, FAIL, INFO = "[ ok ]", "[FAIL]", "      "
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}

PROSE_PROMPT = ("Reply with exactly one word: READY. Do not explain, do not add punctuation, "
                "do not continue after the word.")
JSON_PROMPT = 'Reply with this JSON object and nothing else: {"ready": true, "word": "READY"}'


class _Report:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def say(self, tag: str, text: str) -> None:
        line = f"{tag} {text}"
        self.lines.append(line)
        print(line, flush=True)

    def text(self) -> str:
        return "\n".join(self.lines)


def _refuse(rep: _Report, reason: str) -> int:
    rep.say(FAIL, reason)
    return 2


def main() -> int:
    rep = _Report()
    rep.say(INFO, "LexResearch AI - hosted model health check")
    cfg = Settings().model_copy(
        update={"cache_dir": Path(tempfile.gettempdir()) / "lexresearch-web-ai-check"})
    rep.say(INFO, f"backend    : {cfg.llm_backend}")
    rep.say(INFO, f"endpoint   : {cfg.openai_compatible_base_url or '(unset)'}")
    rep.say(INFO, f"model      : {cfg.openai_compatible_model or '(unset)'}")
    rep.say(INFO, "key        : "
                  f"{'configured' if cfg.openai_compatible_api_key else 'MISSING'} "
                  "(value is never printed)")
    rep.say(INFO, f"free tier  : {cfg.openai_compatible_free_tier}")
    print("", flush=True)
    if cfg.llm_backend != "openai_compatible":
        return _refuse(rep, f"LRP_LLM_BACKEND={cfg.llm_backend!r}; set it to 'openai_compatible'")
    host = (urlparse(cfg.openai_compatible_base_url).hostname or "").lower()
    if host in LOCAL_HOSTS:
        return _refuse(rep, f"{host} is loopback; use scripts/check_local_ai.py for a local model")
    if not (cfg.openai_compatible_base_url and cfg.openai_compatible_api_key
            and cfg.openai_compatible_model):
        return _refuse(rep, "base URL, API key or model name is missing in .env")
    if cfg.offline_mode:
        return _refuse(rep, "LRP_OFFLINE_MODE=true refuses every prompt; unset it")
    if not cfg.openai_compatible_free_tier:
        return _refuse(
            rep,
            "this endpoint is not declared free and a health check has no approval record, so a "
            "paid call cannot be booked from here; set LRP_OPENAI_COMPATIBLE_FREE_TIER=true for a "
            "no-cost key, or verify a paid endpoint inside the app")

    gateway = LLMGateway(None, None, cfg)

    try:
        # A public-looking name can answer with a LAN or metadata address, and the gateway refuses
        # that call. Asking here means the report says "the endpoint is outside the policy" instead of
        # describing a prompt the operator never sent as a network failure.
        validate_outbound_url(cfg.openai_compatible_base_url)
    except UnsafeURLError as exc:
        return _refuse(rep, f"{cfg.openai_compatible_base_url} is outside the outbound policy: {exc}")

    def finish(code: int) -> int:
        if cfg.openai_compatible_api_key and cfg.openai_compatible_api_key in rep.text():
            rep.say(FAIL, "a credential appeared in this report - stopping")
            return 2
        return code

    started = time.perf_counter()
    prose = gateway.complete(PROSE_PROMPT, purpose="health_check", agent="check_web_ai",
                             attended=True)
    elapsed_ms = int((time.perf_counter() - started) * 1000)
    rep.say(INFO, f"prose probe: status={prose.status} model={prose.model or '?'} "
                  f"{elapsed_ms} ms in={prose.input_tokens} out={prose.output_tokens}")
    if not prose.ok:
        rep.say(FAIL, f"no prose answer: {prose.fallback_reason or prose.error or prose.status}")
        return finish(1)
    rep.say(OK, f"prose answer: {prose.text.strip()[:60]!r}")

    payload = gateway.complete(JSON_PROMPT, purpose="health_check", agent="check_web_ai",
                               expects_json=True, attended=True)
    rep.say(INFO, f"json probe : status={payload.status}")
    if not payload.data:
        rep.say(FAIL, "the model did not return parsable JSON even after the repair prompt")
        return finish(1)
    rep.say(OK, f"json answer: {payload.data}")

    rep.say(OK, "hosted inference is working end to end; no credential was printed")
    return finish(0)


if __name__ == "__main__":
    raise SystemExit(main())
