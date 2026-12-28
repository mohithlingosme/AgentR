"""What each approval gate does — and, as importantly, what it does not do.

This used to live in ``api/routes/approvals.py``. It is not HTTP: it is the product's own
statement of the effect of a human decision, and two layers need it. The approval packet builder in
``services`` reads it to describe a gate, the route reads it to fill the same fields into every
response, and the tests read it to prove no gate is unexplained. Kept in the transport layer, the
service had to import upward into the API to say what a gate means, which is how a dependency cycle
starts.

The guarantee every entry encodes: **an approval records a decision; it never performs the gated
act.** Each gate needs both halves, because a client that reads only "unlocks" will infer that
approval set something in motion.
"""
from __future__ import annotations

from legalresearch.domain.enums import ApprovalGate

#: What a gate unblocks, and what it explicitly does *not* do. Shipped in the payload so a client
#: cannot infer permission to act from the existence of an approval.
GATE_EFFECTS: dict[str, dict[str, str]] = {
    ApprovalGate.FINAL_THESIS.value: {
        "unlocks": "the thesis statement is recorded as human-approved",
        "does_not": "it does not verify any claim; claims still need a named human in /evidence",
    },
    ApprovalGate.RESEARCH_PROTOCOL.value: {
        "unlocks": "the protocol version becomes the plan the project states it is working to",
        "does_not": "it does not start a run, contact anyone, or spend anything",
    },
    ApprovalGate.TOPIC_SELECTION.value: {
        "unlocks": "a candidate topic may be promoted to a research question by a named human",
        "does_not": "it does not mark the topic original; originality is a separate assessment",
    },
    ApprovalGate.ORIGINALITY_CONCLUSION.value: {
        "unlocks": "the originality finding may be treated as reviewed by a human",
        "does_not": "it does not issue an originality certificate; none exists in this API",
    },
    ApprovalGate.DISPUTED_INTERPRETATION_SETTLED.value: {
        "unlocks": "the chosen reading of a disputed authority may be relied on in the draft",
        "does_not": "it does not delete the competing reading from the conflict report",
    },
    # The two gates a declared task manifest parks on. Each is enforced where the compiled step is
    # reached: `orchestration/manifest.py` maps an approval type onto it, `services/tasks.py` puts it
    # on the `Step`, and `Orchestrator` refuses the step until a settled decision by a *human* actor
    # exists -- so a manifest that asks for these cannot be satisfied by an automated signer.
    ApprovalGate.PRIMARY_AUTHORITY_REVIEW.value: {
        "unlocks": "a gated run may carry its authority readings forward as reviewed by the researcher",
        "does_not": "it confirms no statute or case and cites nothing as binding; per-authority "
                    "status lives in /legal and the evidence ledger, which this gate does not write",
    },
    ApprovalGate.RESEARCH_GAP_AND_CONTRIBUTION.value: {
        "unlocks": "the gap and the claimed contribution may be used as the draft's stated angle",
        "does_not": "it does not close or re-score a gap in the register; "
                    "POST /projects/{ident}/gaps/{id}/review still needs its own named human",
    },
    ApprovalGate.HUMAN_SUBJECTS.value: {
        "unlocks": "a protocol note that human participants were cleared",
        "does_not": "it is not an ethics clearance document and no data is collected here",
    },
    ApprovalGate.FINAL_MANUSCRIPT.value: {
        "unlocks": "the manuscript version may be marked approved for the researcher's records",
        "does_not": "it does not submit, upload or email the manuscript anywhere",
    },
    ApprovalGate.JOURNAL_SELECTION.value: {
        "unlocks": "a venue may be marked selected for the researcher's own workflow",
        "does_not": "it does not contact the journal and does not reserve anything",
    },
    ApprovalGate.CONTACT_EDITOR.value: {
        "unlocks": "nothing automatically: this API has no email capability",
        "does_not": "no message is composed or sent by the platform",
    },
    ApprovalGate.SUBMIT_PAPER.value: {
        "unlocks": "nothing automatically: submission stays a human act outside this API",
        "does_not": "POST /journals/submissions/{id}/submit answers 409 even when approved",
    },
    ApprovalGate.MAKE_PAYMENT.value: {
        "unlocks": "a human may then declare an amount already paid, for the record",
        "does_not": "no payment, purchase or subscription is made by any endpoint",
    },
    ApprovalGate.PAID_API_SPEND.value: {
        "unlocks": "the cost controller may allow a paid call inside the approved ceiling",
        "does_not": "it does not raise LRP_ALLOW_PAID_APIS and does not bill anything by itself",
    },
    ApprovalGate.SHARE_CONFIDENTIAL.value: {
        "unlocks": "a labelled document may be marked shareable by the researcher",
        "does_not": "nothing is transmitted anywhere by this platform",
    },
    ApprovalGate.EXTERNAL_MODEL_UPLOAD.value: {
        "unlocks": "the pipeline may send text to an external model it is configured with",
        "does_not": "it does not widen the paid-API switch and logs every such step",
    },
}

def effect_of(gate: str) -> dict[str, str]:
    """The two-sentence description of ``gate``; empty for a gate this table does not know."""
    return GATE_EFFECTS.get(str(gate or "").upper(), {})
