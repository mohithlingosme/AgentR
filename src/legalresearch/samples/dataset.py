"""Synthetic sample content for LexResearch AI — the product-spec §11 test case.

WHAT THIS FILE IS
-----------------
A pile of *content*: Python constants and dicts describing the demo dataset that
``legalresearch.samples.seed`` writes to the database. It performs no I/O at all — no
network, no database, no filesystem, no imports from the service layer — so it can be
read (and diffed) on its own, and so the honesty rules below are auditable in one place.

EVERYTHING IN HERE IS SYNTHETIC
-------------------------------
* The project brief (title, research problem, six research questions, comparators,
  budget, OSCOLA, the six-pillar proposed contribution) is reproduced from the product
  specification §11 as the named initial test case. It is the platform's own test
  fixture, not a real researcher's registered project.
* The **legal authorities** are real instrument *names* taken verbatim from §11's reading
  list. Nothing else about them is real data here: no section text, no paragraph numbers,
  no act numbers, no commencement dates, no amendment history, no holdings, no
  quotations. Each row is recorded with ``legal_status = UNKNOWN``,
  ``binding_weight = UNKNOWN`` (or ``VOLUNTARY_GUIDANCE`` for guidance) and
  ``verification_status = NOT_VERIFIED`` — the state the platform reserves for a human
  who has actually opened the official text. Where a URL is present it is the **root
  domain of the official portal** for that body, nothing more, and it is labelled
  "not link-verified in this sample".
* The **academic literature** is fabricated. The titles carry a ``SAMPLE —`` prefix, the
  authors are the conventional placeholders (Doe / Roe), the venues say "(illustrative
  venue — does not exist)", the DOIs use the ``10.5555/`` reserved for documentation and
  testing, and every abstract begins ``SYNTHETIC ABSTRACT (this publication does not
  exist)``. These records exist so the screening, dedup and paywall views have rows to
  render. They are not citations and must never be cited.
* The **claims** are statements *about the shape of this seeded dataset and about what the
  §11 research questions ask*. None of them asserts a legal proposition about India,
  Singapore or the EU, because asserting one without having read the primary text is
  exactly what this platform forbids.
* The **manuscript** is a skeleton: real section headings for this topic, with every body
  paragraph replaced by ``[RESEARCHER TO COMPLETE]`` and a ``[[CLM-xxxx]]`` citation
  marker. No prose and no footnotes have been generated.
* The **journal** record is illustrative. No ISSN (a made-up ISSN could point at a real
  journal), no indexing claim in either direction.
* The **cost** rows are INR 0.00 and are labelled as illustrative. No API call was made
  by the seeder, so no ``api_usage`` rows are written.

Enum-valued fields are written here as plain strings and coerced with the real enums in
``seed.py``, so this module stays free of imports from the rest of the package.
"""
from __future__ import annotations

# --------------------------------------------------------------------------- warnings

#: Printed by the seeder and stored in the audit trail. Exact text required by the brief.
SAMPLE_WARNING = (
    "Sample data is synthetic and unverified. It is not legal authority and must not be cited."
)

SAMPLE_DATASET_VERSION = "2026.11-1"

#: Tagged onto every note field this seeder writes, so a row is identifiable afterwards.
SAMPLE_TAG = "SAMPLE"

NO_TEXT_QUOTED = (
    "No statutory or regulatory text, section number, paragraph number, commencement date "
    "or holding is recorded in this sample: none was read, so none could be transcribed."
)

NOT_LINK_VERIFIED = "Portal root domain only; not link-verified in this sample."


# --------------------------------------------------------------------------- project
# Product spec §11, "Research project: initial test case". Quoted in substance.

SAMPLE_PROJECT_CODE = "PRJ-SAMPLE-AGAI-DL"

PROJECT = {
    "code": SAMPLE_PROJECT_CODE,
    "title": (
        "From Model Governance to Autonomous Action: Legal Attribution and Accountability "
        "for Agentic AI in India's Digital Lending Ecosystem."
    ),
    "research_problem": (
        "To what extent does the existing Indian legal framework adequately attribute, "
        "allocate and remedy legal consequences arising from autonomous actions performed "
        "by agentic AI within digital lending arrangements involving RBI-regulated entities, "
        "Lending Service Providers and external AI providers?"
    ),
    "jurisdiction": "India",
    "comparators": ["Singapore", "European Union"],
    "budget_inr": 200.0,
    "paid_api_budget_inr": 0.0,
    "currency": "INR",
    "citation_style": "OSCOLA",
    "cut_off_note": (
        "No search cut-off date is recorded: this dataset was written without querying any "
        "catalogue, so there is no search date to report."
    ),
    "keywords": [
        "agentic AI", "digital lending", "legal attribution", "accountability",
        "agency", "RBI", "lending service providers", "consumer protection",
        "data protection", "comparative law", "India", "Singapore", "European Union",
    ],
    "abstract": (
        "SAMPLE DATASET (synthetic, unverified). This project reproduces the initial test "
        "case from the product specification §11 so the platform's views can be exercised "
        "without a research session. The registered legal materials are the instruments "
        "named in §11, entered as names plus an official portal root and left UNKNOWN / "
        "NOT_VERIFIED pending a human reading; no provision text or date is recorded. The "
        "literature, the journal candidate and the cost rows are fabricated placeholders "
        "with reserved or absent identifiers. Nothing in this project is legal authority "
        "and nothing in it may be cited."
    ),
}

# ------------------------------------------------------------------- research questions
# The six questions of §11, in order. `rationale` says which question the seeded corpus is
# meant to exercise; it asserts nothing about the law.

RESEARCH_QUESTIONS = [
    {
        "code": "RQ-01",
        "question": (
            "How do Sections 10A and 11 of the Information Technology Act interact with the "
            "agency provisions of the Indian Contract Act in attributing AI-generated "
            "communications and transactions?"
        ),
        "question_type": "doctrinal",
        "jurisdiction": "India",
        "methodology_hint": "doctrinal",
        "priority": 1,
        "rationale": (
            "§11 question 1. Attributing an automated communication to a human principal is "
            "the load-bearing step of the whole project, so it is the first question the "
            "evidence ledger has to serve. The section numbers appear here because the "
            "product brief names them; their text has not been read or recorded."
        ),
    },
    {
        "code": "RQ-02",
        "question": (
            "How should responsibility be allocated between regulated entities, Lending "
            "Service Providers and AI providers?"
        ),
        "question_type": "doctrinal",
        "jurisdiction": "India",
        "methodology_hint": "doctrinal",
        "priority": 2,
        "rationale": (
            "§11 question 2. Allocation across a three-party chain is where a single "
            "contract-law answer stops being sufficient, so the corpus needs rows about each "
            "party rather than about 'AI' in general."
        ),
    },
    {
        "code": "RQ-03",
        "question": (
            "Do existing RBI digital lending and outsourcing requirements adequately address "
            "autonomous AI decision-making?"
        ),
        "question_type": "regulatory",
        "jurisdiction": "India",
        "methodology_hint": "regulatory analysis",
        "priority": 3,
        "rationale": (
            "§11 question 3. Answers depend on regulator instruments whose text is not in "
            "this dataset, so the seeded authority rows are deliberately left unverified: "
            "the gap the UI must show is real."
        ),
    },
    {
        "code": "RQ-04",
        "question": (
            "What duties arise for institutions that authorise AI agents to perform "
            "consequential customer-facing functions?"
        ),
        "question_type": "doctrinal",
        "jurisdiction": "India",
        "methodology_hint": "doctrinal",
        "priority": 4,
        "rationale": (
            "§11 question 4. 'Authorise' is the operative word, which is why the hypothesis "
            "below puts authority and authorisation first among the six pillars."
        ),
    },
    {
        "code": "RQ-05",
        "question": (
            "How should borrowers obtain explanations, challenge decisions and seek remedies?"
        ),
        "question_type": "remedial",
        "jurisdiction": "India",
        "methodology_hint": "doctrinal plus empirical context",
        "priority": 5,
        "rationale": (
            "§11 question 5. A remedy question cannot be answered from liability rules alone, "
            "so the seeded claims include one with no supporting evidence at all, which is "
            "what an unresolved remedy gap looks like in the ledger."
        ),
    },
    {
        "code": "RQ-06",
        "question": (
            "What additional regulatory safeguards are justified through comparison with "
            "Singapore and the European Union?"
        ),
        "question_type": "comparative",
        "jurisdiction": "India",
        "methodology_hint": "comparative",
        "priority": 6,
        "rationale": (
            "§11 question 6, with the comparators the brief nominates. No foreign instrument "
            "is registered in this dataset: naming a foreign statute without having read it "
            "would import an unverified claim into a corpus that is meant to demonstrate "
            "verified-versus-unverified states."
        ),
    },
]

# ---------------------------------------------------------------------- hypothesis
# §11: "Proposed original contribution ... Treat this as a hypothesis to test, not an
# established conclusion." Every field below is framed as a question, never an answer.

HYPOTHESIS = {
    "name": "Financial Agent Accountability Framework",
    "framing": (
        "HYPOTHESIS TO TEST — not a conclusion, not a finding, and not a proposal this "
        "platform endorses. It is recorded because §11 names it as the contribution the "
        "test project must try to establish."
    ),
    "statement": (
        "HYPOTHESIS (untested): that a Financial Agent Accountability Framework organised "
        "around six pillars — authority and authorisation, legal attribution, control and "
        "supervision, causation and responsibility, evidence and traceability, and remedies "
        "and redress — can attribute, allocate and remedy the legal consequences of "
        "autonomous agentic-AI action in Indian digital lending better than the existing "
        "framework can. Whether it can is what the research has to determine; nothing in "
        "this dataset shows that it does."
    ),
    "state": "PENDING",
    "pillars": [
        {
            "key": "authority_authorisation",
            "label": "Authority and authorisation",
            "question": (
                "What did the institution actually authorise the agent to do, and to whom was "
                "that authority extended? To be researched; no answer is recorded."
            ),
        },
        {
            "key": "legal_attribution",
            "label": "Legal attribution",
            "question": (
                "Which legal person, if any, is the actor in law for an act performed by an "
                "agent without a specific human instruction? To be researched."
            ),
        },
        {
            "key": "control_supervision",
            "label": "Control and supervision",
            "question": (
                "What level of monitoring, override and escalation would have to be shown for "
                "the authorising institution to be treated as having controlled the agent? "
                "To be researched."
            ),
        },
        {
            "key": "causation_responsibility",
            "label": "Causation and responsibility",
            "question": (
                "How is a loss traced back through a chain of automated steps to a responsible "
                "party? To be researched."
            ),
        },
        {
            "key": "evidence_traceability",
            "label": "Evidence and traceability",
            "question": (
                "What records must exist, in whose hands, and for how long, before any of the "
                "above can be proved or rebutted? To be researched."
            ),
        },
        {
            "key": "remedies_redress",
            "label": "Remedies and redress",
            "question": (
                "What can a borrower actually obtain — explanation, review, correction, "
                "compensation — and from whom? To be researched."
            ),
        },
    ],
}

# ------------------------------------------------------------------- legal authorities
# Instrument NAMES from §11's "Important legal materials to investigate" list, plus the
# root domain of the portal that publishes that body's text. Statutes (Act of Parliament)
# are separated from regulator instruments (directions, guidance, subordinate rules) in
# `class` and in the recorded SourceKind/SourceType/AuthorityWeight, which is the
# distinction the platform's `legal.statutes.classify()` is built to preserve.

# Official portal roots. Root only — never a deep link, because a deep link is a claim about
# where a document lives that this sample has not checked.
PORTALS = {
    "india_code": "https://indiacode.nic.in/",
    "rbi": "https://www.rbi.org.in/",
    "meity": "https://www.meity.gov.in/",
    "dpdp": "https://www.dpdpact.gov.in/",
    "egazette": "https://egazette.gov.in/",
    "consumeraffairs": "https://consumeraffairs.gov.in/",
    "mca": "https://www.mca.gov.in/",
}

LEGAL_AUTHORITIES = [
    # ---------------------------------------------------- Acts of Parliament (statutes)
    {
        "key": "ica_1872",
        "class": "statute",
        "title": "The Indian Contract Act, 1872",
        "short_citation": "Indian Contract Act, 1872",
        "source_type": "STATUTE",
        "kind": "PRIMARY_LEGAL_AUTHORITY",
        "jurisdiction": "India",
        "issuer": "Ministry of Law and Justice, Government of India (India Code)",
        "portal": "india_code",
        "instrument_year": 1872,
        "flagged_provisions": [
            "agency provisions — named by §11 research question 1; text not read"
        ],
        "why": (
            "§11 lists it as material to investigate. Agency and the liability of a principal "
            "for an agent's act is the doctrine RQ-1 asks about, so the whole attribution "
            "argument is accountable to this instrument."
        ),
    },
    {
        "key": "ita_2000",
        "class": "statute",
        "title": "The Information Technology Act, 2000",
        "short_citation": "Information Technology Act, 2000",
        "source_type": "STATUTE",
        "kind": "PRIMARY_LEGAL_AUTHORITY",
        "jurisdiction": "India",
        "issuer": "Ministry of Law and Justice, Government of India (India Code)",
        "portal": "india_code",
        "instrument_year": 2000,
        "flagged_provisions": [
            "sections 10A and 11 — the numbers are given in §11 research question 1; their "
            "text is not recorded here and must be read from the official version"
        ],
        "why": (
            "§11 names sections 10A and 11 of this Act in the first research question, which "
            "makes it the primary instrument for attributing electronic communication and "
            "record-keeping to a legal person."
        ),
    },
    {
        "key": "bra_1949",
        "class": "statute",
        "title": "The Banking Regulation Act, 1949",
        "short_citation": "Banking Regulation Act, 1949",
        "source_type": "STATUTE",
        "kind": "PRIMARY_LEGAL_AUTHORITY",
        "jurisdiction": "India",
        "issuer": "Ministry of Law and Justice, Government of India (India Code)",
        "portal": "india_code",
        "instrument_year": 1949,
        "flagged_provisions": [],
        "why": (
            "§11 lists it. It is the statute under which the 'RBI-regulated entity' of the "
            "research problem is regulated, so the duty questions RQ-3 and RQ-4 have to be "
            "read against it."
        ),
    },
    {
        "key": "dpdp_act_2023",
        "class": "statute",
        "title": "The Digital Personal Data Protection Act, 2023",
        "short_citation": "Digital Personal Data Protection Act, 2023",
        "source_type": "STATUTE",
        "kind": "PRIMARY_LEGAL_AUTHORITY",
        "jurisdiction": "India",
        "issuer": "Ministry of Law and Justice, Government of India (India Code)",
        "portal": "india_code",
        "instrument_year": 2023,
        "flagged_provisions": [],
        "why": (
            "§11 lists it. Automated lending decisions process personal data, so the "
            "explanation-and-remedy question RQ-5 runs partly through this Act rather than "
            "through contract law."
        ),
        "extra_note": (
            "Commencement is staged and is a fact about the world that must be confirmed "
            "against the official notifications; no commencement date is recorded in this "
            "sample, which is why legal_status stays UNKNOWN."
        ),
    },
    {
        "key": "cpa_2019",
        "class": "statute",
        "title": "The Consumer Protection Act, 2019",
        "short_citation": "Consumer Protection Act, 2019",
        "source_type": "STATUTE",
        "kind": "PRIMARY_LEGAL_AUTHORITY",
        "jurisdiction": "India",
        "issuer": "Ministry of Law and Justice, Government of India (India Code)",
        "portal": "india_code",
        "instrument_year": 2019,
        "flagged_provisions": [],
        "why": (
            "§11 lists it. Whether a borrower before an automated lender is a 'consumer' with "
            "a deficiency-services claim is the most direct route to the redress RQ-5 asks "
            "about."
        ),
        "extra_note": "Portal of the administering ministry: https://consumeraffairs.gov.in/ (not link-verified here).",
    },
    {
        "key": "bsa_2023",
        "class": "statute",
        "title": "The Bharatiya Sakshya Adhiniyam, 2023",
        "short_citation": "Bharatiya Sakshya Adhiniyam, 2023",
        "source_type": "STATUTE",
        "kind": "PRIMARY_LEGAL_AUTHORITY",
        "jurisdiction": "India",
        "issuer": "Ministry of Law and Justice, Government of India (India Code)",
        "portal": "india_code",
        "instrument_year": 2023,
        "flagged_provisions": [],
        "why": (
            "§11 lists it. The evidence-and-traceability pillar is an evidentiary question "
            "before it is a liability question: a machine record has to be admissible and "
            "attributable, which is what this Act governs in place of the 1872 Evidence Act."
        ),
        "extra_note": (
            "Whether and how it supersedes the Indian Evidence Act, 1872 for a given record is "
            "a point to confirm; no transition provision is recorded in this sample."
        ),
    },
    {
        "key": "companies_2013",
        "class": "statute",
        "title": "The Companies Act, 2013",
        "short_citation": "Companies Act, 2013",
        "source_type": "STATUTE",
        "kind": "PRIMARY_LEGAL_AUTHORITY",
        "jurisdiction": "India",
        "issuer": "Ministry of Law and Justice, Government of India (India Code)",
        "portal": "india_code",
        "instrument_year": 2013,
        "flagged_provisions": [],
        "why": (
            "§11 lists it. Allocation of responsibility to a regulated entity runs through "
            "the acts of its organs and officers, which is company law before it is "
            "technology law."
        ),
        "extra_note": "Portal of the administering ministry: https://www.mca.gov.in/ (not link-verified here).",
    },
    # ------------------------------------------------- regulator instruments (RBI, etc.)
    {
        "key": "rbi_digital_lending_2025",
        "class": "regulator_instrument",
        "title": "Reserve Bank of India — digital lending directions, 2025 (per §11 reading list)",
        "short_citation": "RBI digital lending directions (2025)",
        "source_type": "REGULATOR_DIRECTION",
        "kind": "PRIMARY_LEGAL_AUTHORITY",
        "jurisdiction": "India",
        "issuer": "Reserve Bank of India",
        "portal": "rbi",
        "instrument_year": 2025,
        "flagged_provisions": [],
        "why": (
            "§11 lists 'RBI Digital Lending Directions, 2025' and RQ-3 asks whether these "
            "requirements address autonomous AI decision-making at all."
        ),
        "extra_note": (
            "The exact instrument title, number, issue date and applicability dates are not "
            "recorded in this sample; only the name used in §11 and the regulator's portal "
            "root. Whether the instrument binds a given class of lender is a human legal "
            "judgement, so binding_weight stays UNKNOWN."
        ),
    },
    {
        "key": "rbi_it_outsourcing_2023",
        "class": "regulator_instrument",
        "title": (
            "Reserve Bank of India — information technology outsourcing directions, 2023 "
            "(per §11 reading list)"
        ),
        "short_citation": "RBI IT outsourcing directions (2023)",
        "source_type": "REGULATOR_DIRECTION",
        "kind": "PRIMARY_LEGAL_AUTHORITY",
        "jurisdiction": "India",
        "issuer": "Reserve Bank of India",
        "portal": "rbi",
        "instrument_year": 2023,
        "flagged_provisions": [],
        "why": (
            "§11 lists 'RBI IT Outsourcing Directions, 2023'. An external AI provider sitting "
            "behind a lender's customer-facing agent is the outsourcing relationship RQ-2 and "
            "RQ-3 are about."
        ),
        "extra_note": (
            "Exact master-direction number and dates not recorded; see the regulator's own "
            "published text."
        ),
    },
    {
        "key": "nbfc_outsourcing",
        "class": "regulator_instrument",
        "title": "Applicable NBFC outsourcing directions (Reserve Bank of India)",
        "short_citation": "NBFC outsourcing directions (applicable text to be identified)",
        "source_type": "REGULATOR_DIRECTION",
        "kind": "PRIMARY_LEGAL_AUTHORITY",
        "jurisdiction": "India",
        "issuer": "Reserve Bank of India",
        "portal": "rbi",
        "instrument_year": None,
        "flagged_provisions": [],
        "why": (
            "§11 lists 'applicable NBFC outsourcing directions' without a year. Many digital "
            "lenders are NBFCs rather than banks, so the outsourcing analysis forks here."
        ),
        "extra_note": (
            "No year is recorded because §11 gives none and none was verified: identifying "
            "which NBFC instrument applies, and in what version, is the first research task "
            "against this row."
        ),
    },
    {
        "key": "rbi_raai_2026",
        "class": "regulator_guidance",
        "title": "Reserve Bank of India — RAAI guidance, 2026 (per §11 reading list)",
        "short_citation": "RBI RAAI guidance (2026)",
        "source_type": "REGULATOR_GUIDANCE",
        # Deliberately a different class from the directions above: guidance recorded through
        # classify() lands in OFFICIAL_POLICY_DOCUMENT / VOLUNTARY_GUIDANCE, which is what
        # stops it being cited as binding law.
        "kind": "OFFICIAL_POLICY_DOCUMENT",
        "jurisdiction": "India",
        "issuer": "Reserve Bank of India",
        "portal": "rbi",
        "instrument_year": 2026,
        "flagged_provisions": [],
        "why": (
            "§11 lists 'RBI RAAI Guidance, 2026' as material to investigate. It is recorded "
            "apart from the directions because a guidance document does not, on its face, "
            "impose a legal obligation; treating it as if it did would inflate the argument."
        ),
        "extra_note": (
            "'RAAI' is expanded as Responsible Adoption of Artificial Intelligence in the "
            "public discussion of this guidance, but the document's exact title, date and "
            "status (guidance, circular or framework) are not verified in this sample. Whether "
            "it is voluntary or mandatory is a question for the researcher, not an assumption."
        ),
    },
    {
        "key": "dpdp_rules_2025",
        "class": "subordinate_legislation",
        "title": "Digital Personal Data Protection Rules, 2025",
        "short_citation": "DPDP Rules, 2025",
        "source_type": "SUBORDINATE_LEGISLATION",
        "kind": "PRIMARY_LEGAL_AUTHORITY",
        "jurisdiction": "India",
        "issuer": "Ministry of Electronics and Information Technology, Government of India",
        "portal": "dpdp",
        "instrument_year": 2025,
        "flagged_provisions": [],
        "why": (
            "§11 lists 'DPDP Rules, 2025'. The operative detail for automated processing sits "
            "in subordinate legislation, so RQ-5 cannot be answered from the Act alone."
        ),
        "extra_note": (
            "Portal root of the Act's dedicated site is recorded (https://www.dpdpact.gov.in/); "
            "no rule number, gazette reference or date is recorded. Related portal: "
            "https://www.meity.gov.in/ — not link-verified here."
        ),
    },
    {
        "key": "dpdp_commencement",
        "class": "gazette_notification",
        "title": "Digital Personal Data Protection Act, 2023 — commencement notifications",
        "short_citation": "DPDP commencement notifications (sequence to be identified)",
        "source_type": "GAZETTE_NOTIFICATION",
        "kind": "PRIMARY_LEGAL_AUTHORITY",
        "jurisdiction": "India",
        "issuer": "e-Gazette, Government of India",
        "portal": "egazette",
        "instrument_year": None,
        "flagged_provisions": [],
        "why": (
            "§11 lists 'DPDP Rules, 2025 and commencement notifications'. Commencement is "
            "staged, so which obligations were live at the time of a lending decision is a "
            "date question with a documentary answer."
        ),
        "extra_note": (
            "No notification numbers or dates are recorded. Establishing the sequence of "
            "commencement notifications against the Gazette is a research task; the row exists "
            "to hold that task, not to answer it."
        ),
    },
]


# --------------------------------------------------------------------- literature
# 8 fabricated scholarly records: 6 distinct + 2 near-duplicate copies that form the two
# dedup pairs. Identifiers are reserved or absent; nothing here resolves anywhere.

# Every record below carries the ``SAMPLE —`` title prefix and an abstract that says it does
# not exist. Authors are the conventional placeholders. DOIs use ``10.5555/`` (reserved for
# documentation and testing) or are left absent.
def _abs(text: str) -> str:
    return (
        "SYNTHETIC ABSTRACT (this publication does not exist): " + text
        + " Written for the LexResearch AI sample dataset only; not a citation."
    )


LITERATURE = [
    {
        "key": "lit_attribution_agency",
        "title": (
            "SAMPLE — Attributing the Acts of Autonomous Software Agents: Agency Doctrine and "
            "the Indian Digital Lending Stack"
        ),
        "authors": ["Doe, Jane T.", "Roe, Samuel A."],
        "year": 2026,
        "venue": "Sample Journal of Illustrative Legal Scholarship (illustrative venue — does not exist)",
        "doi": "10.5555/legalresearch.sample.0001",
        "access": "METADATA_ONLY",
        "peer_reviewed": None,
        "screening": "INCLUDE",
        "screening_reason": (
            "SAMPLE decision (illustrative, not a real screening outcome): placeholder record "
            "whose topic matches RQ-1, so the ledger has something to mark as included."
        ),
        "abstract": _abs(
            "Placeholder record about whether an autonomous software agent's communication can "
            "be attributed to the entity that deployed it."
        ),
        "topic_of": "RQ-01",
        "note": "Reserved test-DOI prefix 10.5555; the record does not exist and resolves nowhere.",
    },
    {
        "key": "lit_allocation_chain",
        "title": (
            "SAMPLE — Allocating Liability Across the Lender, Service Provider and Technology "
            "Provider Chain in Market Lending"
        ),
        "authors": ["Roe, Samuel A."],
        "year": 2025,
        "venue": "Illustrative Review of Law and Technology (illustrative venue — does not exist)",
        "doi": "10.5555/legalresearch.sample.0002",
        "access": "FULL_TEXT_OPEN",
        "peer_reviewed": None,
        "screening": "INCLUDE",
        "screening_reason": (
            "SAMPLE decision (illustrative): placeholder matching RQ-2, and the open-access "
            "record the full-text views need."
        ),
        "abstract": _abs(
            "Placeholder record about three-party allocation of responsibility for automated "
            "lending outcomes."
        ),
        "topic_of": "RQ-02",
        "note": (
            "Access is marked open in this synthetic record, but no file was retrieved and no "
            "text was extracted, so full_text_status stays NOT_RETRIEVED."
        ),
    },
    {
        "key": "lit_regulatory_adequacy",
        "title": (
            "SAMPLE — Regulatory Adequacy for Automated Credit Decisions: Reading Prudential "
            "Outsourcing Requirements Against Machine Actors"
        ),
        "authors": ["Doe, Jane T."],
        "year": 2024,
        "venue": "Placeholder Journal of Financial Regulation Studies (illustrative venue — does not exist)",
        "doi": "",
        "access": "METADATA_ONLY",
        "peer_reviewed": None,
        "screening": "REVIEW",
        "screening_reason": (
            "SAMPLE decision (illustrative): placeholder for RQ-3, left for a human because no "
            "DOI and no venue of record make the citation incomplete."
        ),
        "abstract": _abs(
            "Placeholder record about whether outsourcing-focused prudential requirements reach "
            "systems that act without per-decision instruction."
        ),
        "topic_of": "RQ-03",
        "note": "No DOI at all, deliberately, so the dedupe path is the canonical-title key.",
    },
    {
        "key": "lit_deployment_duties",
        "title": (
            "SAMPLE — Duties of Institutions That Deploy Customer-Facing Autonomous Agents in "
            "Retail Lending"
        ),
        "authors": ["Roe, Samuel A.", "Doe, Jane T."],
        "year": 2026,
        "venue": "Sample Journal of Illustrative Legal Scholarship (illustrative venue — does not exist)",
        "doi": "10.5555/legalresearch.sample.0004",
        "access": "FULL_TEXT_FREE_REGISTERED",
        "peer_reviewed": None,
        "screening": "INCLUDE",
        "screening_reason": (
            "SAMPLE decision (illustrative): placeholder matching RQ-4 on authorising duties."
        ),
        "abstract": _abs(
            "Placeholder record about duties arising from the decision to put an agent in front "
            "of customers."
        ),
        "topic_of": "RQ-04",
        "note": "Registered-access placeholder: free to read with an account, which is a distinct state from open.",
    },
    {
        "key": "lit_remedy_procedure",
        "title": (
            "SAMPLE — Explanation, Challenge and Compensation: Procedural Remedies for "
            "Borrowers Subject to Automated Lending Decisions"
        ),
        "authors": ["Doe, Jane T."],
        "year": 2025,
        "venue": "Illustrative Review of Law and Technology (illustrative venue — does not exist)",
        "doi": "10.5555/legalresearch.sample.0005",
        # The paywalled state: metadata and an abstract exist, the full text does not.
        "access": "PAYWALLED",
        "peer_reviewed": None,
        "screening": "REVIEW",
        "screening_reason": (
            "SAMPLE decision (illustrative): RQ-5 placeholder held for review because the full "
            "text is behind a paywall that this platform does not circumvent."
        ),
        "abstract": _abs(
            "Placeholder record about the borrower's ability to obtain reasons, a review and a "
            "remedy."
        ),
        "topic_of": "RQ-05",
        "paywall_note": (
            "Synthetic paywall: abstract-only access recorded so the library view can show a "
            "PAYWALLED record. No copy was obtained and none may be sought by circumvention."
        ),
        "note": "This is the abstract-only demo row required by the sample brief.",
    },
    {
        "key": "lit_comparative_sg_eu",
        "title": (
            "SAMPLE — Comparative Safeguards for Automated Credit Decision-Making in Singapore "
        "and the European Union"
        ),
        "authors": ["Roe, Samuel A."],
        "year": 2024,
        "venue": "Placeholder Journal of Comparative Technology Law (illustrative venue — does not exist)",
        "doi": "10.5555/legalresearch.sample.0006",
        "access": "METADATA_ONLY",
        "peer_reviewed": None,
        "screening": "EXCLUDE",
        "screening_reason": (
            "SAMPLE decision (illustrative): excluded to demonstrate the excluded bucket, on the "
            "placeholder ground 'comparator material deferred until the Indian position is "
            "settled'. It is not a judgement about any real publication."
        ),
        "abstract": _abs(
            "Placeholder record gesturing at the Singapore and EU comparators named in RQ-6."
        ),
        "topic_of": "RQ-06",
        "note": (
            "No foreign instrument is registered alongside it: naming the EU AI Act or MAS "
            "guidance without verified text would import an unverified claim."
        ),
    },
    # ------------------------------------------------------------------ near-duplicate pair A
    {
        "key": "lit_attribution_agency_variant",
        "title": (
            "SAMPLE — Attributing the Acts of Autonomous Software Agents: Agency Doctrine and "
            "the Digital Lending Stack in India"
        ),
        "authors": ["Doe, Jane T.", "Roe, Samuel A."],
        "year": 2026,
        "venue": "Sample Journal of Illustrative Legal Scholarship (illustrative venue — does not exist)",
        # Different reserved DOI, so ingest creates a second row instead of merging — and the
        # near-identical title is what makes the dedup review fire.
        "doi": "10.5555/legalresearch.sample.0007",
        "access": "METADATA_ONLY",
        "peer_reviewed": None,
        "screening": "UNSCREENED",
        "screening_reason": "",
        "abstract": _abs(
            "Second copy of the placeholder record above, with the title word order changed, to "
            "give the duplicate-review view a pair to resolve."
        ),
        "topic_of": "RQ-01",
        "near_duplicate_of": "lit_attribution_agency",
        "note": "Deliberate near-duplicate of the attribution placeholder: merge is a human decision.",
    },
    # ------------------------------------------------------------------ near-duplicate pair B
    {
        "key": "lit_deployment_duties_variant",
        "title": (
            "SAMPLE — Duties of Institutions That Deploy Customer-Facing Autonomous Agents in "
            "Retail Lending in India"
        ),
        "authors": ["Roe, Samuel A.", "Doe, Jane T."],
        "year": 2026,
        "venue": "Illustrative Review of Law and Technology (illustrative venue — does not exist)",
        "doi": "",
        # No DOI either: the two copies differ only in title and venue, which is the ordinary
        # real-world shape of a duplicate found across two catalogues.
        "access": "METADATA_ONLY",
        "peer_reviewed": None,
        "screening": "UNSCREENED",
        "screening_reason": "",
        "abstract": _abs(
            "Second copy of the deployment-duties placeholder, for the dedup review view."
        ),
        "topic_of": "RQ-04",
        "near_duplicate_of": "lit_deployment_duties",
        "note": "Deliberate near-duplicate of the deployment-duties placeholder.",
    },
]


# ---------------------------------------------------------------------------- claims
# Provenance AI_EXTRACTION: these are machine-derived notes about the *sample corpus and the
# brief's own questions*. They assert nothing about what Indian, Singaporean or EU law
# requires, because no primary text was read to form such an opinion.

CLAIMS = [
    {
        "key": "clm_attribution_step",
        "text": (
            "SAMPLE (machine-derived, unverified): the §11 research design treats attribution "
            "as a separate step from liability — RQ-1 asks how IT Act sections 10A and 11 "
            "interact with the agency provisions of the Indian Contract Act before RQ-2 asks "
            "how responsibility is allocated, so the project assumes an automated act is not "
            "automatically the deployer's act."
        ),
        "claim_type": "research_design",
        "expected_source_kind": "SECONDARY_COMMENTARY",
        "jurisdiction": "India",
        "statute_ref": "Information Technology Act, 2000 (ss. 10A, 11 as named in §11); Indian Contract Act, 1872 (agency provisions as named in §11)",
        "importance": "SUPPORTING",
        "question_code": "RQ-01",
        "thesis_link": "Pillar 2: legal attribution",
        "evidence": {
            "source_key": "lit_attribution_agency",
            "relation": "SUPPORTS",
            "pinpoint": "SAMPLE locator — placeholder record, no text read",
            "section_ref": "s. 1 (synthetic placeholder, not a real provision)",
            "confidence": 0.3,
            "note": (
                "Attached to a synthetic record so the ledger shows a located, still-unverified "
                "link. No quotation is recorded because no text exists to quote."
            ),
        },
        "notes": "Machine-derived note about the shape of the brief, not a legal proposition.",
    },
    {
        "key": "clm_three_party_gap",
        "text": (
            "SAMPLE (machine-derived, unverified): within this seeded corpus the allocation "
            "question RQ-2 is served by placeholder records that discuss the lender / service "
            "provider / technology provider chain as a single unit, so the corpus does not "
            "separate the three parties' positions well enough to support an argument."
        ),
        "claim_type": "corpus_observation",
        "expected_source_kind": "SCHOLARLY_PUBLICATION",
        "jurisdiction": "India",
        "importance": "SUPPORTING",
        "question_code": "RQ-02",
        "thesis_link": "Pillar 1: authority and authorisation",
        "evidence": {
            "source_key": "lit_allocation_chain",
            "relation": "SUPPORTS",
            "pinpoint": "SAMPLE locator — open-access placeholder, full text never retrieved",
            "section_ref": "s. 2 (synthetic placeholder, not a real provision)",
            "confidence": 0.3,
            "note": "Full-text status is NOT_RETRIEVED, so this link has a locator but no located text.",
        },
        "notes": "An observation about the sample library, recorded so the ledger is not empty.",
    },
    {
        "key": "clm_remedy_route",
        "text": (
            "SAMPLE (deliberately unsupported): RQ-5's remedy question — how a borrower obtains "
            "an explanation, challenges a decision and claims redress — is left in this dataset "
            "with no supporting evidence attached, so the ledger reports it as a gap rather "
            "than as a finding."
        ),
        "claim_type": "open_question",
        "expected_source_kind": "PRIMARY_LEGAL_AUTHORITY",
        "jurisdiction": "India",
        "importance": "CORE",
        "question_code": "RQ-05",
        "thesis_link": "Pillar 6: remedies and redress",
        "evidence": None,
        "notes": (
            "No evidence is attached on purpose: a CORE claim with no supporting source is what "
            "makes the 'unsupported claims' and 'unverified core' views show something. It must "
            "not be marked verified, and no substitute citation may be invented for it."
        ),
    },
]


# ------------------------------------------------------------------------ manuscript
# Section headings appropriate to this topic. Bodies are placeholders plus citation markers;
# `{CLM:<key>}` is replaced with the seeded claim's real code by seed.py.

MANUSCRIPT = {
    "kind": "LAW_REVIEW_ARTICLE",
    "label": "Sample manuscript skeleton (§11 test project)",
    "citation_style": "OSCOLA",
    "sections": [
        {
            "heading": "I. Introduction: Autonomous Action in Indian Digital Lending",
            "purpose": (
                "State the problem, the parties (regulated entity, lending service provider, "
                "external AI provider) and why an agent's act is not self-attributing."
            ),
            "body": (
                "[RESEARCHER TO COMPLETE — no draft prose is provided in this sample dataset.]\n\n"
                "Working thesis is a HYPOTHESIS pending human approval: "
                "{HYPOTHESIS_SHORT}\n\n"
                "Supporting claim: [[{CLM:clm_attribution_step}]]"
            ),
            "status": "STUB",
        },
        {
            "heading": "II. Research Problem, Questions and Method",
            "purpose": "Reproduce the §11 problem and the six questions; state the doctrinal and comparative method.",
            "body": (
                "[RESEARCHER TO COMPLETE — the six registered research questions are in the "
                "project record (RQ-01 to RQ-06); they are not restated here so that the draft "
                "cannot drift from the registered version.]\n\n"
                "Method note: {METHOD_NOTE}"
            ),
            "status": "STUB",
        },
        {
            "heading": "III. Attribution of AI-Generated Communications: IT Act Sections 10A and 11 and the Agency Provisions",
            "purpose": "Answer RQ-1 from the primary texts, once read.",
            "body": (
                "[RESEARCHER TO COMPLETE — must be written from the official text of the "
                "instruments, which is not in this dataset.]\n\n"
                "Provision text has not been retrieved for any registered authority, so no "
                "section of either Act may be quoted or characterised here yet.\n\n"
                "Machine-derived note on the research design: [[{CLM:clm_attribution_step}]]"
            ),
            "status": "STUB",
        },
        {
            "heading": "IV. Allocating Responsibility Between Regulated Entities, Lending Service Providers and AI Providers",
            "purpose": "Answer RQ-2: contractual allocation, regulatory responsibility and fault between three parties.",
            "body": (
                "[RESEARCHER TO COMPLETE — needs the outsourcing instruments read first.]\n\n"
                "Corpus observation (unverified): [[{CLM:clm_three_party_gap}]]"
            ),
            "status": "STUB",
        },
        {
            "heading": "V. RBI Digital Lending and Outsourcing Requirements: Coverage of Autonomous Decision-Making",
            "purpose": "Answer RQ-3 against the regulator instruments named in §11.",
            "body": (
                "[RESEARCHER TO COMPLETE — the registered RBI rows carry no paragraph numbers "
                "and no text, so this section has no citable support yet.]\n\n"
                "Note: guidance instruments in the register are recorded separately from "
                "directions precisely because their binding character is a question here, not "
                "an assumption."
            ),
            "status": "STUB",
        },
        {
            "heading": "VI. Duties Arising From Authorising Consequential Customer-Facing AI",
            "purpose": "Answer RQ-4: what a lender owes when it authorises an agent to act.",
            "body": (
                "[RESEARCHER TO COMPLETE — the authority/authorisation pillar of the hypothesis "
                "has to be argued, not asserted.]\n\n"
                "[AUTHOR INPUT NEEDED — the hypothesis is a framework to test; the draft must "
                "say what evidence would falsify it.]"
            ),
            "status": "STUB",
        },
        {
            "heading": "VII. Borrower Explanation, Challenge and Remedy",
            "purpose": "Answer RQ-5 across data protection, consumer protection and evidence routes.",
            "body": (
                "[RESEARCHER TO COMPLETE — the registered claim for this section has no "
                "supporting evidence at all, which is the honest state of this section.]\n\n"
                "Unresolved: [[{CLM:clm_remedy_route}]]"
            ),
            "status": "STUB",
        },
        {
            "heading": "VIII. Comparative Safeguards: Singapore and the European Union",
            "purpose": "Answer RQ-6; justification for the comparators, then enforcement and remedies, not just black-letter law.",
            "body": (
                "[RESEARCHER TO COMPLETE — no foreign instrument is registered in this dataset, "
                "so no comparator proposition may be stated yet.]\n\n"
                "Comparator selection must be justified by legal family, shared institutions and "
                "functional equivalence before any similarity is reported."
            ),
            "status": "STUB",
        },
        {
            "heading": "IX. The Financial Agent Accountability Framework as a Hypothesis",
            "purpose": "Set out the six pillars and what would count against them.",
            "body": (
                "[RESEARCHER TO COMPLETE — the six pillars are recorded in the project as a "
                "HYPOTHESIS TO TEST, never as a conclusion.]\n\n"
                "Pillars as registered: {PILLAR_LIST}"
            ),
            "status": "STUB",
        },
        {
            "heading": "X. Conclusion: What the Evidence in This Project Does and Does Not Show",
            "purpose": "Conclude only as far as the verified evidence reaches.",
            "body": (
                "[RESEARCHER TO COMPLETE — no conclusion is drafted, because every authority row "
                "in this project is still UNCONFIRMED and no claim is VERIFIED.]\n\n"
                "{CLOSING_NOTE}"
            ),
            "status": "STUB",
        },
    ],
}


# --------------------------------------------------------------------------- journal
# One illustrative candidate. Deliberately NO ISSN: any plausible-looking ISSN string could
# collide with a real journal's identity, which would be a fabricated bibliographic claim.

JOURNAL = {
    "code": "JR-SAMPLE-01",
    "title": "Sample Illustrated Journal of Law and Technology (illustrative record — not a real journal)",
    "publisher": "Illustrative Publisher (does not exist)",
    "issn_print": "",
    "issn_electronic": "",
    "homepage": "",
    "submission_url": "",
    "author_guidelines_url": "",
    "editorial_board_url": "",
    "scope": (
        "SAMPLE record used to exercise the journal views. Scope shown here is a description of "
        "what the demo project is about, not a statement by any real journal: Indian technology "
        "and financial regulation, with comparative material."
    ),
    "jurisdiction_focus": ["India", "Singapore", "European Union"],
    "subjects": ["law", "technology regulation", "financial regulation"],
    "frequency": "",
    "is_open_access": None,
    "APC_amount": "",
    "APC_notes": (
        "No fee is recorded, and none is asserted. An article processing charge is a money "
        "commitment and may only be entered after a person reads the journal's own statement."
    ),
    "APC_verified": False,
    "peer_review_policy": "",
    "peer_review_basis": "Not stated on any record this sample holds.",
    "indexing_claims": [],
    "indexing_check_indexes": ["DOAJ", "Scopus", "Web of Science (ESCI)", "UGC-CARE"],
    "match_score": 0.0,
    "match_rationale": (
        "Not scored: this record is illustrative. A match score against a fake venue would "
        "imply a real ranking."
    ),
    "legitimacy_state": "DISCOVERED",
    "notes": (
        "SAMPLE — illustrative journal candidate. No ISSN, homepage, indexing or fee of any kind "
        "is asserted for this record, in either direction. It exists so the shortlist and "
        "legitimacy views have a row to display. assess_legitimacy() with run_checks=False is the "
        "next step a researcher takes; this seeder does not run it, because a machine must not "
        "produce a legitimacy verdict for a journal it has never contacted. No submission is "
        "prepared and nothing is sent anywhere."
    ),
}


# ---------------------------------------------------------------------------- costs
# Ledger rows only, all zero, all labelled. No api_usage rows: those assert a call actually
# happened (endpoint, status code, latency), and the seeder made none.

COST_ENTRIES = [
    {
        "key": "free_openalex",
        "provider": "openalex",
        "cost_class": "FREE",
        "amount_inr": 0.0,
        "item": "SAMPLE — illustrative free metadata search (no call was made)",
        "purpose": (
            "Demonstrates a zero-cost ledger row for a free provider so the budget views have "
            "something to sum. This is an illustrative entry: the seeder made no network request."
        ),
    },
    {
        "key": "free_crossref",
        "provider": "crossref",
        "cost_class": "FREE",
        "amount_inr": 0.0,
        "item": "SAMPLE — illustrative free DOI lookup (no call was made)",
        "purpose": (
            "Second zero-cost row so the ledger shows a provider breakdown rather than one line."
        ),
    },
    {
        "key": "free_rbi_portal",
        "provider": "rbi",
        "cost_class": "FREE",
        "amount_inr": 0.0,
        "item": "SAMPLE — illustrative free regulator-portal listing (no call was made)",
        "purpose": "Zero-cost row for a legal source, to show legal and scholarly providers side by side.",
    },
    {
        "key": "manual_example",
        "provider": "manual",
        "cost_class": "HUMAN",
        "amount_inr": 0.0,
        "manual": True,
        "item": "SAMPLE — example of a human-declared cost (amount deliberately INR 0.00)",
        "purpose": (
            "Shows the shape of an operator-entered cost — a researcher-declared item with a "
            "named approver and a receipt field — without asserting that any money was spent. "
            "The amount is zero because no payment of any kind occurred."
        ),
        "approved_by": "sample dataset (no human approver — see note)",
        "receipt": "none: illustrative row, no transaction",
    },
]


# ------------------------------------------------------------------------ approvals
# Exactly the gates the pipeline parks on. Every one is created PENDING by request_approval();
# none may be approved by code. `action_never_taken` is repeated in each detail line so nobody
# reading an approval thinks the platform has already done the thing.

APPROVAL_GATES = [
    {
        "gate": "FINAL_THESIS",
        "title": "Approve the working thesis (hypothesis) as the project's position",
        "detail": (
            "The Financial Agent Accountability Framework is recorded as a HYPOTHESIS TO TEST, "
            "with six pillars. It has not been adopted as a conclusion and no automated step "
            "may adopt it. Nothing has been settled: this request is open, not granted."
        ),
        "stage": "PROBLEM_FORMULATION",
    },
    {
        "gate": "ORIGINALITY_CONCLUSION",
        "title": "Confirm the originality conclusion",
        "detail": (
            "No originality report was generated by the seeder, because the seeded corpus is "
            "fabricated and an overlap result computed over it would be meaningless. A machine "
            "may report overlap; only a person may declare a gap novel."
        ),
        "stage": "ORIGINALITY_ASSESSMENT",
    },
    {
        "gate": "FINAL_MANUSCRIPT",
        "title": "Approve the manuscript as final",
        "detail": (
            "The seeded manuscript is a skeleton: headings plus [RESEARCHER TO COMPLETE] "
            "placeholders and claim markers. No prose of any kind has been drafted for it, so "
            "there is nothing that could be called final."
        ),
        "stage": "MANUSCRIPT_DRAFTING",
    },
    {
        "gate": "JOURNAL_SELECTION",
        "title": "Select the submission journal",
        "detail": (
            "The only journal row in this project is an illustrative record with no ISSN, no "
            "homepage and no indexing assertion. It is not a real venue and must not be chosen."
        ),
        "stage": "JOURNAL_DISCOVERY",
    },
    {
        "gate": "CONTACT_EDITOR",
        "title": "Approve contacting an editor",
        "detail": "No email, letter or enquiry has been drafted or sent. Nothing has been contacted.",
        "stage": "PUBLICATION_PREPARATION",
    },
    {
        "gate": "SUBMIT_PAPER",
        "title": "Record the author's own decision to submit",
        "detail": (
            "No submission has been made and the platform has no path to make one. This gate "
            "records a decision a human takes elsewhere, after the fact."
        ),
        "stage": "PUBLICATION_PREPARATION",
    },
    {
        "gate": "MAKE_PAYMENT",
        "title": "Approve any publication fee",
        "detail": (
            "No payment of any kind has been made or committed. Seeded cost rows total INR 0.00 "
            "and the paid-API budget for this project is INR 0.00."
        ),
        "stage": "PUBLICATION_PREPARATION",
    },
]
