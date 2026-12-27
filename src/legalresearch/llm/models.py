"""Typed model profiles by task, so a step knows what its model is expected to carry.

Charter card LRAI-CFG-004 asks for a declared profile per task type instead of one global guess:
the context window the step may fill, whether it expects structured output, an output budget and
a resource note. Before this module the gateway had a single hardcoded ``num_ctx`` of 8192 for
every agent, which is too small for a manuscript revision and misleading for a one-line
classification.

Two honesty rules live here:

* ``context_window_tokens`` is a *declared* budget for the request, not a measured capability of
  whatever model the operator happens to have pulled. Nothing in this module probes the model —
  ``LLMGateway.status``/``model_health`` is what reports whether the runtime actually answers.
* ``structured_output`` means the prompt asks for JSON and this program parses and repairs it. It
  is not a vendor guarantee that a model complies; a non-complying answer is reported as a
  fallback, never silently accepted.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

#: Steps with no declared task still get a budget; this is the value the gateway used before
#: profiles existed, so adding the table changes nothing for an unclassified caller.
DEFAULT_KEY = "general"

#: The single hard ceiling. A profile may ask for less, never more than the local runtime is
#: configured to accept, and the request body is what the operator can read in the log.
MAX_CONTEXT_TOKENS = 32768


@dataclass(frozen=True)
class ModelProfile:
    key: str
    label: str
    context_window_tokens: int
    max_output_tokens: int
    structured_output: bool
    notes: str
    #: Prompt placeholders this task is expected to fill, so the profile can say what it budgets.
    inputs: tuple[str, ...] = field(default_factory=tuple)

    def clamp_output(self, requested: int | None) -> int:
        """The output budget this task may use, bounded by the profile."""
        if requested is None:
            return self.max_output_tokens
        try:
            want = int(requested)
        except (TypeError, ValueError):
            return self.max_output_tokens
        if want <= 0:
            return self.max_output_tokens
        return min(want, self.max_output_tokens)

    def request_window(self) -> int:
        return max(1024, min(self.context_window_tokens, MAX_CONTEXT_TOKENS))

    def as_dict(self) -> dict:
        out = asdict(self)
        out["inputs"] = list(self.inputs)
        out["verified_on_this_machine"] = False
        return out


def _p(key: str, label: str, window: int, output: int, structured: bool, notes: str,
       inputs: tuple[str, ...] = ()) -> ModelProfile:
    return ModelProfile(key=key, label=label, context_window_tokens=window,
                        max_output_tokens=output, structured_output=structured,
                        notes=notes, inputs=inputs)


PROFILES: dict[str, ModelProfile] = {
    "general": _p(
        "general", "Unclassified call", 8192, 1024, False,
        "The pre-profile default: a short question against a short answer. Used whenever a caller "
        "names no task, so an unexpected call cannot inherit a manuscript-sized budget."),
    "classification": _p(
        "classification", "Bounded classification or extraction", 8192, 512, True,
        "Few input fields, one small JSON object out. A long answer here is a symptom, not a "
        "feature: the prompts in library.py ask for a verdict plus reasons, never prose."),
    "topic_generation": _p(
        "topic_generation", "Opportunity and candidate question generation", 12288, 2048, True,
        "Carries the profile terms, the theme tally and the candidate seeds. Sized for roughly a "
        "dozen candidates with basis strings, not for open-ended essay writing."),
    "literature": _p(
        "literature", "Literature reading and screening", 16384, 2048, True,
        "Material blocks are capped by prompts.library.material_block, so the window holds the "
        "cap plus the instruction text rather than an unbounded corpus."),
    "legal_analysis": _p(
        "legal_analysis", "Primary-law reading and comparative analysis", 16384, 3072, True,
        "Judgment and statute passages are long and the required output names provisions with "
        "locators, so this is the widest reading budget that still fits a single judgment."),
    "evidence": _p(
        "evidence", "Claim extraction and quote verification", 12288, 2048, True,
        "Every extracted claim must carry its source locator; an answer without one is filtered by "
        "the caller instead of being trusted."),
    "synthesis": _p(
        "synthesis", "Synthesis and posture building", 16384, 3072, True,
        "Reads the evidence ledger rather than raw sources, and must keep counter-evidence in the "
        "output — the budget assumes both sides are named."),
    "manuscript_draft": _p(
        "manuscript_draft", "Manuscript section drafting", 24576, 4096, False,
        "Prose out, not JSON. The largest reading budget because the outline, the claim register "
        "and the cited material all travel with the request."),
    "manuscript_revision": _p(
        "manuscript_revision", "Full-draft revision and redraft", 32768, 4096, False,
        "The whole draft plus the review items. If a local model cannot hold this window the call "
        "fails visibly and the step keeps its deterministic result — it is never silently truncated."),
    "review": _p(
        "review", "Adversarial review and quality audit", 24576, 3072, True,
        "Receives the draft plus the ledger and must return per-item severity; a refusal here is "
        "reported as an unfinished review, not as a clean one."),
    "journal_match": _p(
        "journal_match", "Venue fit and adaptation", 12288, 2048, True,
        "Scores venue scope against the abstract and the contribution claim. Never used to decide "
        "submission: that is a human gate."),
}

#: One entry per roster agent, keyed by the name each agent passes as ``agent=`` and by its
#: matching prompt name (they are identical in llm/agents). Unknown names fall back to "general"
#: rather than inheriting a manuscript-sized budget by accident.
AGENT_PROFILES: dict[str, str] = {
    "research_director": "classification",
    "topic_discovery": "topic_generation",
    "academic_literature": "literature",
    "indian_legal_research": "legal_analysis",
    "case_law_analyst": "legal_analysis",
    "comparative_research": "legal_analysis",
    "evidence_auditor": "evidence",
    "originality_position": "synthesis",
    "critical_review": "review",
    "scholarly_writing": "manuscript_draft",
    "peer_review": "review",
    "journal_discovery": "journal_match",
}

#: Task keys that a caller may name directly, kept explicit so a typo is refused rather than
#: silently downgraded to the default budget.
TASK_KEYS: tuple[str, ...] = tuple(PROFILES)


def profile_for(agent: str = "", task: str = "") -> ModelProfile:
    """Resolve a profile from an explicit task key, then the agent, then the default."""
    key = (task or "").strip().lower()
    if key in PROFILES:
        return PROFILES[key]
    name = (agent or "").strip().lower()
    if name in AGENT_PROFILES:
        return PROFILES[AGENT_PROFILES[name]]
    return PROFILES[DEFAULT_KEY]


def catalog() -> list[dict]:
    """Every profile, for the settings screen and the diagnostics report."""
    return [PROFILES[k].as_dict() for k in TASK_KEYS]


def agent_map() -> dict[str, str]:
    return dict(AGENT_PROFILES)
