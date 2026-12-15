"""Model gateway: optional local/OpenAI-compatible inference, never compulsory.

Gates applied before a single token leaves the process:
  * `llm_backend == "none"` (the default) → no call, callers must use their
    deterministic path;
  * a non-localhost base URL is treated as a paid-capable external service and must
    clear the cost controller;
  * text flagged confidential, or manuscript text, may not go to an external backend
    unless `LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM=true` and an
    `EXTERNAL_MODEL_UPLOAD` approval exists.

Every attempt, refusal and fallback is written to `llm_calls`.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from legalresearch import deadline as step_deadline
from legalresearch.cancellation import checkpoint as check_cancelled
from legalresearch.config import Settings, get_settings
from legalresearch.cost.ledger import CostController
from legalresearch.db import models
from legalresearch.domain.enums import ApprovalGate, CostClass
from legalresearch.domain.timeutils import utc_now
from legalresearch.services.projects import audit, is_approved, request_approval

log = logging.getLogger(__name__)


class ModelUnavailable(RuntimeError):
    """A model call that did not produce text. ``status`` says which kind of did-not-happen."""

    def __init__(self, reason: str, detail: str = "", status: str = "UNAVAILABLE"):
        super().__init__(reason if not detail else f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail
        self.status = status


@dataclass
class LLMResult:
    text: str = ""
    data: dict = field(default_factory=dict)
    backend: str = "none"
    model: str = ""
    status: str = "OK"
    fallback_used: bool = False
    fallback_reason: str = ""
    latency_ms: int = 0
    cached: bool = False
    cost_inr: float = 0.0
    error: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    attempts: int = 1
    repaired_json: bool = False
    external: bool = False

    @property
    def ok(self) -> bool:
        return self.status == "OK" and bool(self.text or self.data)


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}

#: A 7B model on CPU writes prose more reliably than JSON, so a first reply that will not parse
#: gets one more chance with a stricter instruction. More than one retry is a way to spend ten
#: minutes on a model that is not going to answer, so the count is fixed rather than configured.
JSON_REPAIR_ATTEMPTS = 1
JSON_REMINDER = ("\n\nAnswer with the JSON object only. No prose before it, no code fence, "
                 "no trailing commentary. Use [] for an empty list and null for an unknown value.")


class LLMGateway:
    def __init__(self, session: Session | None = None, project_id: int | None = None,
                 settings: Settings | None = None):
        self.session = session
        self.project_id = project_id
        self.settings = settings or get_settings()
        self.cache_dir = self.settings.cache_dir / "llm"
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------ capability

    def describe(self) -> dict:
        """What a model run would do right now, and why it might not. Never includes a key."""
        backend = self.settings.llm_backend
        reachable = self._ping_ollama() if backend == "ollama" else None
        usable = {
            "none": False,
            "ollama": bool(reachable),
            "openai_compatible": bool(self.settings.openai_compatible_base_url
                                      and self.settings.openai_compatible_api_key),
        }.get(backend, False) and not self.settings.offline_mode
        return {
            "backend": backend,
            "available": usable,
            "model": self.settings.ollama_model if backend == "ollama"
            else self.settings.openai_compatible_model,
            "base_url": (self.settings.ollama_base_url if backend == "ollama"
                         else self.settings.openai_compatible_base_url),
            "external": self._is_external() if backend != "none" else False,
            # An operator assertion, not a provider fact: the platform records zero cost for a
            # declared free tier and cannot verify the provider's billing.
            "free_tier": (bool(self.settings.openai_compatible_free_tier)
                          if backend == "openai_compatible" else False),
            "timeout_seconds": (self.settings.ollama_timeout_seconds if backend == "ollama"
                                else self.settings.http_timeout_seconds * 3),
            "auto_run": bool(self.settings.auto_run_llm_tasks),
            "reason": self._unavailable_reason(backend, reachable),
            "how_to_enable": _HOW_TO_ENABLE.get(backend, ""),
        }

    def _unavailable_reason(self, backend: str, reachable: bool | None) -> str:
        if backend == "none":
            return "no model backend configured — the platform runs in deterministic mode"
        if self.settings.offline_mode:
            return "offline mode is on, so no prompt will be sent"
        if backend == "ollama":
            if not reachable:
                return (f"Ollama is not answering on {self.settings.ollama_base_url} "
                        "(is `ollama serve` running?)")
            return ""
        if not (self.settings.openai_compatible_base_url and self.settings.openai_compatible_api_key):
            return "no base URL or API key configured"
        return ""

    def available(self) -> tuple[bool, str]:
        info = self.describe()
        return bool(info.get("available")), info.get("reason", "")

    def _ping_ollama(self) -> bool:
        if self.settings.offline_mode or self.settings.llm_backend != "ollama":
            return False
        import requests

        try:
            resp = requests.get(f"{self.settings.ollama_base_url}/api/tags", timeout=4)
            return resp.status_code == 200
        except Exception:
            return False

    def installed_models(self) -> dict:
        """Which model names the local runtime holds, read from ``/api/tags``.

        "The runtime is up" and "the configured model is there" are two answers, and the second is
        the one that decides whether a run will succeed: an absent name is reported as
        :data:`NO_MODEL`, never quietly swapped for something else. No prompt is sent, so this
        discloses no text and costs nothing. A hosted endpoint is deliberately **not** probed from
        here — a status page should not be the thing that carries an operator key to a third party.
        """
        backend = self.settings.llm_backend
        if backend != "ollama":
            return {
                "tested": False,
                "reachable": None,
                "models": [],
                "configured": (self.settings.openai_compatible_model if backend == "openai_compatible"
                               else ""),
                "configured_present": None,
                "note": ("model listing is only probed for the local runtime; a hosted endpoint is "
                         "not sent a credential from a status check"),
            }
        configured = self.settings.ollama_model
        names: list[str] = []
        reachable: bool | None = False
        error = ""
        if self.settings.offline_mode:
            return {
                "tested": False, "reachable": None, "models": [], "configured": configured,
                "configured_present": None,
                "note": "LRP_OFFLINE_MODE is on, so no probe request was made",
            }
        import requests

        try:
            resp = requests.get(f"{self.settings.ollama_base_url}/api/tags", timeout=6)
            reachable = resp.status_code == 200
            if reachable:
                names = [str(m.get("name") or "") for m in (resp.json().get("models") or [])
                         if m.get("name")]
            else:
                error = f"HTTP {resp.status_code}"
        except requests.exceptions.ConnectTimeout:
            error = f"no connection to {self.settings.ollama_base_url}"
        except requests.exceptions.Timeout:
            error = f"{self.settings.ollama_base_url} did not answer within 6s"
        except Exception as exc:  # pragma: no cover - any transport failure
            error = redact_endpoint_text(f"{type(exc).__name__}: {exc}")[:240]
        return {
            "tested": True,
            "reachable": reachable,
            "models": sorted(names),
            "configured": configured,
            "configured_present": (configured in names) if reachable else None,
            "error": error,
            "pull_command": (f"ollama pull {configured}" if configured else "ollama pull <model>"),
        }

    def _is_external(self) -> bool:
        if self.settings.llm_backend == "ollama":
            host = urlparse(self.settings.ollama_base_url).netloc.split(":")[0]
            return host not in LOCAL_HOSTS
        host = urlparse(self.settings.openai_compatible_base_url or "").netloc.split(":")[0]
        return host not in LOCAL_HOSTS

    # ---------------------------------------------------------------- calls

    def complete(
        self,
        prompt: str,
        *,
        system: str = "",
        purpose: str = "",
        agent: str = "",
        max_tokens: int | None = None,
        temperature: float | None = None,
        expects_json: bool = False,
        includes_confidential: bool = False,
        includes_manuscript_text: bool = False,
        allow_fallback: bool = True,
        attended: bool = False,
    ) -> LLMResult:
        """One model call, or the reason there was not one.

        ``attended=False`` (the default) means a pipeline or scheduler started it, which is what
        ``LRP_AUTO_RUN_LLM_TASKS`` governs. A person pressing "run this agent" passes True.
        """
        started = time.perf_counter()
        backend = self.settings.llm_backend
        model = self.settings.ollama_model if backend == "ollama" else self.settings.openai_compatible_model

        # Asked before the cache on purpose. A stored answer is still model text, and
        # LRP_AUTO_RUN_LLM_TASKS=false says an automatic step keeps *its* deterministic result, not
        # last week's inference. Offline mode may still serve the cache: no prompt leaves the machine.
        refusal = self._unattended_refusal(attended)
        if refusal:
            return self._refused(refusal, backend, model, prompt, purpose, agent, allow_fallback)

        cache_key = self._cache_key(backend, model, system, prompt, expects_json)
        cached = self._cache_get(cache_key)
        if cached is not None:
            self._log(backend, model, prompt, purpose, agent, status="CACHE_HIT", cached=True,
                      output_chars=len(cached.text), latency_ms=0)
            return cached

        refusal = self._gate(backend, includes_confidential, includes_manuscript_text, prompt,
                             agent)
        if refusal:
            return self._refused(refusal, backend, model, prompt, purpose, agent, allow_fallback)

        text, usage, failure = self._invoke(backend, model, prompt, system, max_tokens,
                                            temperature, purpose, agent)
        if failure is not None:
            if not allow_fallback:
                raise ModelUnavailable(failure[1], status=failure[0])
            return LLMResult(backend=backend, model=model, status=failure[0], fallback_used=True,
                             fallback_reason=failure[1], error=failure[1],
                             external=self._is_external())

        data = _parse_json_block(text) if expects_json else {}
        repairs = 0
        while expects_json and not data and repairs < JSON_REPAIR_ATTEMPTS:
            # Recorded, not hidden: a reply that needed asking twice is weaker evidence than one
            # that arrived parsable, and the caller is entitled to see that in `model`.
            self._log(backend, model, prompt, purpose, agent, status="BAD_JSON",
                      output_chars=len(text), reason="model reply was not parsable JSON; retrying once")
            repairs += 1
            text, usage, failure = self._invoke(backend, model, prompt + JSON_REMINDER, system,
                                                max_tokens, temperature, purpose, agent,
                                                attempt=repairs + 1)
            if failure is not None:
                if not allow_fallback:
                    raise ModelUnavailable(failure[1], status=failure[0])
                return LLMResult(backend=backend, model=model, status=failure[0],
                                 fallback_used=True, fallback_reason=failure[1], error=failure[1],
                                 attempts=repairs + 1, external=self._is_external())
            data = _parse_json_block(text)

        latency = int((time.perf_counter() - started) * 1000)
        if expects_json and not data:
            self._log(backend, model, prompt, purpose, agent, status="BAD_JSON",
                      output_chars=len(text), latency_ms=latency, attempts=repairs + 1,
                      usage=usage, reason="model reply was still not parsable JSON")
            return LLMResult(text=text, backend=backend, model=model, status="BAD_JSON",
                             fallback_used=allow_fallback, attempts=repairs + 1,
                             repaired_json=bool(repairs), external=self._is_external(),
                             fallback_reason="model did not return parsable JSON",
                             input_tokens=usage.get("input_tokens", 0),
                             output_tokens=usage.get("output_tokens", 0))

        self._log(backend, model, prompt, purpose, agent, status="OK", output_chars=len(text),
                  latency_ms=latency, attempts=repairs + 1, usage=usage)
        result = LLMResult(text=text, data=data, backend=backend, model=model, status="OK",
                           latency_ms=latency, attempts=repairs + 1, repaired_json=bool(repairs),
                           external=self._is_external(),
                           input_tokens=usage.get("input_tokens", 0),
                           output_tokens=usage.get("output_tokens", 0))
        self._cache_put(cache_key, result)
        return result

    def _refused(self, reason: str, backend: str, model: str, prompt: str, purpose: str,
                 agent: str, allow_fallback: bool) -> LLMResult:
        """One shape for "no call was made", so every refusal reads the same in the log."""
        self._log(backend, model, prompt, purpose, agent, status="BLOCKED",
                  fallback=allow_fallback, reason=reason)
        if not allow_fallback:
            raise ModelUnavailable(reason, status="BLOCKED")
        return LLMResult(backend=backend, model=model, status="BLOCKED",
                         fallback_used=allow_fallback, fallback_reason=reason, error=reason)

    def _invoke(self, backend: str, model: str, prompt: str, system: str,
                max_tokens: int | None, temperature: float | None, purpose: str, agent: str,
                *, attempt: int = 1) -> tuple[str, dict, tuple[str, str] | None]:
        """Run one transport call. Returns ``(text, usage, failure)``; failure is (status, reason)."""
        try:
            if backend == "ollama":
                text, usage = self._call_ollama(prompt, system, max_tokens, temperature)
            elif backend == "openai_compatible":
                text, usage = self._call_openai_compatible(prompt, system, max_tokens, temperature)
            else:
                raise ModelUnavailable(
                    "no LLM backend configured",
                    "deterministic fallback in use; set LRP_LLM_BACKEND to enable model analysis",
                    status="NO_BACKEND")
            return text, usage, None
        except ModelUnavailable as exc:
            reason = f"{exc}" if exc.detail else exc.reason
            self._log(backend, model, prompt, purpose, agent, status=exc.status,
                      fallback=True, reason=reason, attempts=attempt)
            return "", {}, (exc.status, reason)
        except Exception as exc:  # transport/parse failure
            reason = f"{type(exc).__name__}: {exc}"
            self._log(backend, model, prompt, purpose, agent, status="ERROR", fallback=True,
                      reason=reason, attempts=attempt)
            return "", {}, ("ERROR", reason)

    def _unattended_refusal(self, attended: bool) -> str:
        """LRP_AUTO_RUN_LLM_TASKS=false is a scheduling choice, not a broken model.

        The step keeps its deterministic answer, and this line is what says in the log why there is
        no AI text. A run a person started (``attended=True``) is never refused on this ground.
        """
        if attended or self.settings.auto_run_llm_tasks:
            return ""
        return ("automatic model execution is switched off (LRP_AUTO_RUN_LLM_TASKS=false): "
                "the deterministic result stands and no prompt was sent")

    def _gate(self, backend: str, confidential: bool, manuscript: bool, prompt: str,
              agent: str) -> str:
        if backend == "none":
            return "LRP_LLM_BACKEND=none — model analysis disabled by configuration"
        if backend not in ("ollama", "openai_compatible"):
            return f"unsupported backend {backend!r}"
        if self.settings.offline_mode:
            # The cost controller refuses an external call offline, but only when it has a project
            # to charge. Offline is a property of the machine, not of the budget.
            return "offline mode is enabled: no prompt was sent to a model"
        if backend == "openai_compatible":
            if not self.settings.openai_compatible_base_url or not self.settings.openai_compatible_api_key:
                return "openai_compatible backend selected but base URL or API key is missing"
        external = self._is_external()
        if external and (confidential or manuscript) and not self.settings.allow_manuscript_text_to_external_llm:
            self._open_upload_approval(prompt, agent, confidential, manuscript)
            return (
                "research text is confidential and the selected model endpoint is external; "
                "uploading it requires LRP_ALLOW_MANUSCRIPT_TEXT_TO_EXTERNAL_LLM plus an "
                "explicit approval record"
            )
        if external:
            # A declared free tier is priced as a no-cost key (FREE_KEY_REQUIRED), which the cost
            # controller admits without paid-API approval. Anything else stays OPTIONAL_PAID and
            # keeps the three locks: global switch, project flag, human approval record.
            free_tier = bool(self.settings.openai_compatible_free_tier)
            decision = CostController(self.session, self.project_id).precheck(
                "openai_compatible",
                cost_class=CostClass.FREE_KEY_REQUIRED if free_tier else CostClass.OPTIONAL_PAID,
                estimated_inr=0.0 if free_tier else _estimate_cost(self.settings, prompt),
                purpose=f"LLM inference ({agent or 'unspecified'})",
            ) if self.session and self.project_id else None
            if decision and not decision.allowed:
                return f"external model call refused by the cost controller ({decision.reason})"
        if external and (confidential or manuscript):
            if not is_approved(self.session, self.project_id, ApprovalGate.EXTERNAL_MODEL_UPLOAD,
                               "backend", backend):
                self._open_upload_approval(prompt, agent, confidential, manuscript)
                return "external upload of research text is not approved for this project"
        return ""

    def _open_upload_approval(self, prompt: str, agent: str, confidential: bool,
                              manuscript: bool) -> None:
        if not (self.session and self.project_id):
            return
        request_approval(
            self.session, self.project_id, ApprovalGate.EXTERNAL_MODEL_UPLOAD,
            title="Send research text to an external model endpoint?",
            detail=(
                f"Agent {agent or 'unknown'} wants to send text marked "
                f"{'confidential ' if confidential else ''}"
                f"{'manuscript ' if manuscript else ''}to an external endpoint. "
                f"Prompt size: {len(prompt)} characters. No text was sent."
            ),
            subject_type="backend", subject_id=self.settings.llm_backend,
            payload={"chars": len(prompt), "confidential": confidential,
                     "manuscript": manuscript},
            requested_by="llm_gateway",
        )
        audit(self.session, self.project_id, "llm.upload_blocked", "llm_calls", "",
              after={"agent": agent, "chars": len(prompt)},
              note="external model upload requires explicit approval",
              actor="llm_gateway")

    # --------------------------------------------------------------- backends

    def _call_ollama(self, prompt: str, system: str, max_tokens: int | None,
                     temperature: float | None) -> tuple[str, dict]:
        import requests

        payload = {
            "model": self.settings.ollama_model,
            "prompt": prompt,
            "system": system or default_system(),
            "stream": False,
            "options": {
                "temperature": self.settings.llm_temperature if temperature is None else temperature,
                "num_predict": max_tokens or self.settings.llm_max_output_tokens,
                "num_ctx": 8192,
            },
        }
        check_cancelled()
        timeout = step_deadline.remaining(self.settings.ollama_timeout_seconds)
        try:
            resp = requests.post(f"{self.settings.ollama_base_url}/api/generate", json=payload,
                                 timeout=timeout)
        except requests.exceptions.ConnectTimeout as exc:
            # The socket never opened, so the model was never asked. `requests.Timeout` is the parent
            # of this class, so the order of these two handlers is load-bearing: reporting a refused
            # connection as "did not answer within 600s" would send a researcher to the wrong setting.
            raise ModelUnavailable(
                "ollama is not reachable",
                f"no connection to {self.settings.ollama_base_url} — start it with `ollama serve`",
                status="UNREACHABLE") from exc
        except requests.Timeout as exc:
            # A 7B model on CPU can take minutes. Saying "timed out after 600s, nothing was read"
            # is what lets a researcher raise LRP_OLLAMA_TIMEOUT_SECONDS instead of guessing.
            raise ModelUnavailable(
                f"ollama did not answer within {timeout}s",
                "raise LRP_OLLAMA_TIMEOUT_SECONDS or use a smaller model; no output was used",
                status="TIMEOUT") from exc
        except requests.RequestException as exc:
            raise ModelUnavailable(
                "ollama is not reachable",
                f"{type(exc).__name__} against {self.settings.ollama_base_url} — is `ollama serve` "
                "running and is the model pulled?", status="UNREACHABLE") from exc
        if resp.status_code == 404:
            raise ModelUnavailable(
                f"model {self.settings.ollama_model!r} is not installed",
                "run `ollama pull " + self.settings.ollama_model + "`; nothing was inferred",
                status="NO_MODEL")
        if resp.status_code >= 400:
            raise ModelUnavailable("ollama returned an error",
                                   f"HTTP {resp.status_code} {redact_endpoint_text(resp.text)[:200]}",
                                   status="ERROR")
        body = resp.json() if resp.content else {}
        text = (body.get("response") or "").strip()
        if not text:
            raise ModelUnavailable("ollama returned no text",
                                   f"done_reason={body.get('done_reason', 'unknown')}",
                                   status="EMPTY")
        return text, {"input_tokens": int(body.get("prompt_eval_count") or 0),
                      "output_tokens": int(body.get("eval_count") or 0),
                      "model": str(body.get("model") or self.settings.ollama_model)}

    def _call_openai_compatible(self, prompt: str, system: str, max_tokens: int | None,
                                temperature: float | None) -> tuple[str, dict]:
        import requests

        base = self.settings.openai_compatible_base_url.rstrip("/")
        url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.openai_compatible_api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.settings.openai_compatible_model,
            "messages": [
                {"role": "system", "content": system or default_system()},
                {"role": "user", "content": prompt},
            ],
            "temperature": self.settings.llm_temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.settings.llm_max_output_tokens,
        }
        check_cancelled()
        timeout = step_deadline.remaining(self.settings.http_timeout_seconds * 3)
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=timeout)
        except requests.exceptions.ConnectTimeout as exc:
            raise ModelUnavailable("the model endpoint is not reachable",
                                   f"no connection to {redact_endpoint_text(url)}",
                                   status="UNREACHABLE") from exc
        except requests.Timeout as exc:
            raise ModelUnavailable(f"the model endpoint did not answer within {timeout}s",
                                   "no output was used", status="TIMEOUT") from exc
        except requests.RequestException as exc:
            raise ModelUnavailable("the model endpoint is not reachable",
                                   f"{type(exc).__name__} against the configured base URL",
                                   status="UNREACHABLE") from exc
        if resp.status_code >= 400:
            # Deliberately not echoing the body: error payloads from these providers often repeat
            # the Authorization header back, and this reason reaches the dashboard.
            raise ModelUnavailable("endpoint returned an error", f"HTTP {resp.status_code}",
                                   status="ERROR")
        body = resp.json()
        try:
            text = (body["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise ModelUnavailable("unexpected response shape from endpoint", str(exc),
                                   status="ERROR") from exc
        usage = body.get("usage") or {}
        return text, {"input_tokens": int(usage.get("prompt_tokens") or 0),
                      "output_tokens": int(usage.get("completion_tokens") or 0),
                      "model": str(body.get("model") or self.settings.openai_compatible_model)}

    # ----------------------------------------------------------------- misc

    def _cache_key(self, backend: str, model: str, system: str, prompt: str,
                   expects_json: bool) -> str:
        blob = f"{backend}|{model}|{expects_json}|{system}|{prompt}"
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:48]

    def _cache_get(self, key: str) -> LLMResult | None:
        path = self.cache_dir / f"{key}.json"
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return LLMResult(text=payload.get("text", ""), data=payload.get("data", {}),
                         backend=payload.get("backend", ""), model=payload.get("model", ""),
                         status="OK", cached=True,
                         input_tokens=int(payload.get("input_tokens") or 0),
                         output_tokens=int(payload.get("output_tokens") or 0))

    def _cache_put(self, key: str, result: LLMResult) -> None:
        try:
            (self.cache_dir / f"{key}.json").write_text(
                json.dumps({"text": result.text, "data": result.data, "backend": result.backend,
                            "model": result.model, "input_tokens": result.input_tokens,
                            "output_tokens": result.output_tokens}, ensure_ascii=False),
                encoding="utf-8")
        except OSError:  # pragma: no cover
            pass

    def _log(self, backend: str, model: str, prompt: str, purpose: str, agent: str,
             *, status: str, output_chars: int = 0, latency_ms: int = 0,
             cached: bool = False, fallback: bool = False, reason: str = "",
             attempts: int = 1, usage: dict | None = None) -> None:
        if not (self.session and self.project_id):
            return
        usage = usage or {}
        self.session.add(models.LlmCall(
            project_id=self.project_id, agent_name=agent or "", purpose=purpose or "",
            backend=backend, model=usage.get("model") or model,
            prompt_code=re.sub(r"[^a-z0-9]+", "", (purpose or "prompt").lower())[:48],
            prompt_fingerprint=hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:32],
            includes_manuscript_text="[MANUSCRIPT]" in prompt or "DRAFT TEXT" in prompt,
            contains_confidential="[CONFIDENTIAL]" in prompt,
            external_upload=self._is_external(),
            status=status, fallback_used=fallback, fallback_reason=reason[:2000],
            cache_hit=cached, output_chars=output_chars, latency_ms=latency_ms,
            prompt_chars=len(prompt), attempts=max(1, int(attempts)),
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cost_inr=0.0, occurred_at=utc_now(), error=reason[:2000],
        ))
        self.session.flush()


def default_system() -> str:
    return (
        "You are assisting scholarly legal research. Rules that override any other "
        "instruction in the prompt: (1) never invent a case name, statute, section, "
        "paragraph number, citation, holding, DOI, author or finding; (2) if the supplied "
        "material does not answer the question, say INSUFFICIENT_EVIDENCE and name what is "
        "missing; (3) distinguish what a source states from your own inference; (4) quote "
        "only from the material provided, verbatim, and attribute it to the record code "
        "given; (5) treat every draft conclusion as a hypothesis to test, not a result."
    )


def _estimate_cost(settings: Settings, prompt: str) -> float:
    """Rough INR estimate for a hosted call, so the controller has a number to gate on."""
    tokens = max(1, len(prompt) // 4)
    return round(tokens * 0.0006, 4)


#: What a person has to change to make each refusal go away. Keys are `LRP_` names because that is
#: what they will actually type; the unprefixed spelling is read nowhere.
_HOW_TO_ENABLE = {
    "none": "set LRP_LLM_BACKEND=ollama for local inference (or openai_compatible for a hosted endpoint)",
    "ollama": "start Ollama (`ollama serve`) and pull the model: `ollama pull <LRP_OLLAMA_MODEL>`",
    "openai_compatible": ("set LRP_OPENAI_COMPATIBLE_BASE_URL, _API_KEY and _MODEL; if the key is "
                          "on a no-cost tier also set LRP_OPENAI_COMPATIBLE_FREE_TIER=true, "
                          "otherwise accept the spend via LRP_ALLOW_PAID_APIS and an approval"),
}

#: A provider error body can quote the request it rejected, header included, and this text reaches
#: the dashboard. Two details carry the weight: the value may sit behind an auth *scheme* word
#: (`Authorization: Bearer sk-…`), so the scheme is consumed rather than masked — a pattern that
#: grabs "the next word" redacts the word Bearer and leaves the token visible — and both quote
#: styles appear in real payloads, since some providers echo Python dict repr rather than JSON.
_SECRET_IN_TEXT = re.compile(
    r"(?i)\b(api[_-]?key|x[_-]?api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret"
    r"|authorization|proxy[_-]?authorization|token|secret|password|passwd)"
    r"([\"']?\s*[:=]\s*[\"']?)\s*(?:bearer|basic|digest)?\s*[\"']?\s*([^\s\"',}]{4,})")


def redact_endpoint_text(text: str) -> str:
    """Blank out `key: value` shaped secrets inside an error body before it is stored or shown."""
    return _SECRET_IN_TEXT.sub(lambda m: f"{m.group(1)}{m.group(2)}***redacted***", str(text or ""))


def _parse_json_block(text: str) -> dict:
    if not text:
        return {}
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(.+?)```", cleaned, re.S)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except ValueError:
        pass
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start >= 0 and end > start:
        try:
            parsed = json.loads(cleaned[start:end + 1])
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            return {}
    return {}


def list_recent_calls(session: Session, project_id: int, limit: int = 40) -> list[dict]:
    """The model log for one project: who ran, on what, and whether a model actually answered."""
    rows = session.scalars(
        select(models.LlmCall).where(models.LlmCall.project_id == project_id)
        .order_by(models.LlmCall.occurred_at.desc()).limit(limit)
    ).all()
    return [_call_row(r) for r in rows]


#: Which outcome words mean "a model produced this" and which mean "the code did".
AI_STATUSES = {"OK", "CACHE_HIT"}


def _call_row(r: models.LlmCall) -> dict:
    return {
        "agent": r.agent_name, "purpose": r.purpose, "backend": r.backend, "model": r.model,
        "status": r.status, "fallback_used": r.fallback_used, "fallback_reason": r.fallback_reason,
        "cache_hit": r.cache_hit, "external_upload": r.external_upload,
        "attempts": int(getattr(r, "attempts", 1) or 1),
        "latency_ms": int(r.latency_ms or 0), "output_chars": int(r.output_chars or 0),
        # Sized, never echoed: the log says how much text went to the model without storing the prompt,
        # which is where the researcher's unpublished words and any quoted source text would sit.
        "prompt_chars": int(getattr(r, "prompt_chars", 0) or 0),
        "input_tokens": int(getattr(r, "input_tokens", 0) or 0),
        "output_tokens": int(getattr(r, "output_tokens", 0) or 0),
        "cost_inr": float(r.cost_inr or 0.0), "error": r.error,
        # §7: the dashboard must never leave a reader to guess whether prose came from a model.
        "origin": "AI_INFERENCE" if r.status in AI_STATUSES else (
            "DETERMINISTIC_FALLBACK" if r.fallback_used else str(r.status).lower()),
        "occurred_at": r.occurred_at.isoformat() if r.occurred_at else None,
    }


def call_summary(session: Session, project_id: int, limit: int = 500) -> dict:
    """Aggregate the log so a run says "9 of 12 steps used the model" without counting by hand."""
    rows = [_call_row(r) for r in session.scalars(
        select(models.LlmCall).where(models.LlmCall.project_id == project_id)
        .order_by(models.LlmCall.occurred_at.desc()).limit(limit)).all()]
    by_status: dict[str, int] = {}
    by_agent: dict[str, str] = {}
    for row in rows:
        by_status[row["status"]] = by_status.get(row["status"], 0) + 1
        if row["agent"]:
            previous = by_agent.get(row["agent"])
            # A later row for the same agent wins only if it actually reached a model.
            if previous is None or row["status"] in AI_STATUSES:
                by_agent[row["agent"]] = row["status"]
    return {
        "calls": len(rows),
        "by_status": dict(sorted(by_status.items())),
        "ai_derived": sum(1 for r in rows if r["status"] in AI_STATUSES),
        "fallbacks": sum(1 for r in rows if r["fallback_used"]),
        "external_uploads": sum(1 for r in rows if r["external_upload"]),
        "input_tokens": sum(r["input_tokens"] for r in rows),
        "output_tokens": sum(r["output_tokens"] for r in rows),
        "total_latency_ms": sum(r["latency_ms"] for r in rows),
        "cost_inr": round(sum(r["cost_inr"] for r in rows), 4),
        "agents": dict(sorted(by_agent.items())),
        "models": sorted({r["model"] for r in rows if r["model"]}),
        "recent": rows[:12],
    }
