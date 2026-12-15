"""The evidence agent: it fills the ledger with machine-derived claims, then says what they cannot show.

§8 asks for full-text extraction and §20 for a status on every claim. Both already live in
``legalresearch.evidence``: ``harvest`` reads stored text and writes candidate propositions,
``ledger`` links each one to a source with a locator. Neither decides truth —
``ledger.set_claim_verification`` raises ``VerificationDenied`` for a machine signer, and this agent
runs on the machine side of that line. So it harvests, then reports the shape of what it made: which
claims have a pinpoint, which have nothing behind them, which rest on secondary commentary alone, and
how many are quotable because a verbatim line was actually found.

The count of ``VERIFIED`` claims is reported, never moved. An agent that could raise a claim to
verified would be the hole in the whole design.
"""
from __future__ import annotations

from sqlalchemy import func, select

from legalresearch.db import models
from legalresearch.domain.enums import ProvenanceKind, SourceKind, TaskKind, VerificationStatus
from legalresearch.llm.agents.base import Agent, AgentOutput


class EvidenceAuditor(Agent):
    name = "evidence_auditor"
    title = "Evidence and Extraction Auditor"
    prompt_name = "evidence_auditor"
    kind = TaskKind.LLM_ANALYTICAL
    duties = (
        "extract candidate claims from stored full text, statutory provisions and case material",
        "keep every extracted claim open as NOT_VERIFIED",
        "report which claims carry a locator and a quotable quote",
        "separate claims supported by primary text from those resting on commentary alone",
        "name the evidence a human would have to read to settle each open claim",
    )

    def run(self, payload: dict | None = None) -> AgentOutput:
        from legalresearch.evidence import harvest as evidence_harvest
        from legalresearch.evidence import ledger

        payload = payload or {}
        # commit=False: the caller owns the transaction. ``run_agent`` persists and commits, and a
        # job that fails half-way through the roster must not leave a claim in between states.
        harvest = evidence_harvest.harvest_claims(self.session, self.project_id,
                                                 limits=payload.get("limits"), commit=False)
        rows = ledger.ledger_rows(self.session, self.project_id)
        if not self.claims():
            self.add_limitation("no stored text to extract from: the collection steps have not "
                                "produced full text, provisions or case summaries yet")
            return self.emit({"claims_total": 0, "created_this_pass": harvest["created"],
                              "insufficient_evidence": True,
                              "what_would_change_this": ("acquire a source with full text, or upload "
                                                          "a PDF the parser can read"),
                              "extraction_paths": harvest["paths"]},
                             status="NO_DATA")

        by_claim: dict[str, dict] = {}
        for row in rows:
            by_claim.setdefault(row["claim_id"], row)
        gaps = evidence_harvest.claim_gaps(self.session, self.project_id)
        statuses = self._status_counts()
        quotable = sorted(code for code, r in by_claim.items() if r["quotable"])
        paraphrase = sorted(
            code for code, r in by_claim.items()
            if str(r["quote_provenance"]) in (ProvenanceKind.AI_EXTRACTION.value,
                                              ProvenanceKind.AI_INFERENCE.value,
                                              ProvenanceKind.METADATA_FIELD.value))
        commentary_only = gaps["commentary_backed_only"]

        result = self.ask({
            "questions": self.question_block(),
            "ledger": self._ledger_block(by_claim),
            "counts": (f"claims={len(by_claim)} quotable={len(quotable)} "
                       f"without_evidence={len(gaps['without_supporting_evidence'])} "
                       f"without_locator={len(gaps['without_locator'])} "
                       f"commentary_only={len(commentary_only)}"),
        })
        model = result.data if (result.ok and isinstance(result.data, dict)) else {}
        status = "LLM_ENRICHED" if model else "DETERMINISTIC"
        if not model:
            self.add_limitation(result.fallback_reason
                                or "no model backend: the ledger is reported as measured, with no "
                                   "suggested reading order")

        out = {
            "claims_total": len(by_claim),
            "created_this_pass": harvest["created"],
            "extraction_paths": harvest["paths"],
            "verification_counts": statuses,
            "verified_total": statuses.get(VerificationStatus.VERIFIED.value, 0),
            "quotable_claims": quotable[:60],
            "quotable_count": len(quotable),
            "supported_by_paraphrase_only": paraphrase[:60],
            "without_supporting_evidence": gaps["without_supporting_evidence"][:60],
            "without_locator": gaps["without_locator"][:60],
            "commentary_backed_only": commentary_only[:60],
            "core_claims_still_unverified": [c.code for c in ledger.unverified_core_claims(
                self.session, self.project_id)][:60],
            "what_this_cannot_show": (
                "a claim with a locator is a claim that can be checked, not a claim that has been "
                "checked; nothing in this report was verified by this run"),
            "suggested_reading": model.get("suggested_reading", []),
            "priority_evidence": model.get("priority_evidence", []),
            "unsupported_propositions": model.get("unsupported_propositions", []),
            "model_note": model.get("summary", ""),
            "human_step": ("a researcher opens each source behind a claim they intend to rely on and "
                           "records VERIFIED or PARTIALLY_VERIFIED themselves"),
        }
        return self.emit(out, status=status, result=result if model else None,
                         limitations=[
                             "extraction reads what this project already holds: an absent full text "
                             "is invisible to it, not disproven",
                             f"{len(gaps['without_supporting_evidence'])} claim(s) have no evidence "
                             "row at all and must not be quoted as findings",
                         ])

    def _status_counts(self) -> dict:
        counts = dict(self.session.execute(
            select(models.ExtractedClaim.verification_status, func.count(models.ExtractedClaim.id))
            .where(models.ExtractedClaim.project_id == self.project_id)
            .group_by(models.ExtractedClaim.verification_status)).all())
        return {str(k): int(v) for k, v in counts.items()}

    def _ledger_block(self, by_claim: dict) -> str:
        """A bounded, honest digest of the ledger for the prompt: status and gap, never a conclusion."""
        lines = []
        for code, row in sorted(by_claim.items())[:40]:
            kind = str(row["source_kind"] or "no source")
            support = (f"{row['supporting_count']} supporting / {row['contradicting_count']} "
                       f"contradicting")
            locator = "locator" if (row["pinpoint"] or row["locator"]) else "NO LOCATOR"
            primary = "" if kind != SourceKind.SECONDARY_COMMENTARY.value else " [commentary only]"
            lines.append(f"{code}: {str(row['claim_text'])[:150]} | {kind} | {support} | {locator}"
                         f"{primary} | {row['claim_verification_status']}")
        return "\n".join(lines) or "(the ledger is empty)"
