"""Agents 8 and 10: scholarly writing, and journal discovery.

The writing agent is citation-fenced: prose may reference only claim codes that exist in
the evidence ledger, and a paragraph the ledger cannot support comes back as a bracketed
author-input request rather than invented text. The journal agent only ranks outlets whose
rows already exist, and copies their verification flags without upgrading them.
"""
from __future__ import annotations

import re
from statistics import mean
from typing import Any

from sqlalchemy import select

from legalresearch.db import models
from legalresearch.domain.enums import (
    ApprovalGate, ApprovalState, HUMAN_ONLY_STATUSES, ProvenanceKind, StageId, TaskKind,
    VerificationStatus,
)
from legalresearch.evidence.ledger import ledger_rows
from legalresearch.journals.discovery import (
    MATCH_WEIGHTS, assessment_text_hash, record_assessment, remaining_budget_inr, score_journal,
)
from legalresearch.llm.agents.base import Agent, AgentOutput, record_decision

OUTLINE = [
    ("Introduction", "state the problem, why it matters now, and the argument", 1400),
    ("Methodology and sources", "what was searched, what was readable, what was not", 900),
    ("The statutory and regulatory framework", "binding instruments and their limits", 2200),
    ("Judicial treatment", "what the courts have actually decided and how it was received", 2200),
    ("Comparative perspective", "justified comparators and transferability", 1800),
    ("Analysis", "the project's own argument, built on the ledger", 2600),
    ("Limitations", "what this article cannot establish", 700),
    ("Conclusion", "what follows, stated at the strength the evidence allows", 800),
]

UNSUPPRESSED = re.compile(r"\[(?:AUTHOR INPUT NEEDED|UNVERIFIED|INFERENCE)[^\]]*\]", re.I)
CITATION_TOKEN = re.compile(r"\bCLM-\d{1,4}\b")
#: A draft citation may carry the state flag below; the fence consumes and rewrites it in place.
CITATION_OR_MARKER = re.compile(r"\bCLM-\d{1,4}\b(?: \[UNVERIFIED:[^\]]*\])?")
UNSETTLED_MARKER = "[UNVERIFIED: {status} — not a human sign-off]"
#: Codes that carry the flag after fencing. Kept separate from ``UNSUPPRESSED`` because the two
#: markers ask for different things: one is a hole to fill in, the other is a sign-off to record.
FLAGGED_CITATION = re.compile(r"\bCLM-\d{1,4}\b(?= \[UNVERIFIED:)")
_WORD = re.compile(r"[A-Za-z][A-Za-z\-]{2,}")
_STOPWORDS = frozenset(
    "about above after again against also among analysis article based been before being "
    "between both cannot could does doing down during each from further have having here "
    "into itself more most other over same should some such than that their them then "
    "there these they this those through under until using very were what when where which "
    "while will with within without would your".split()
)


class ScholarlyWriting(Agent):
    name = "scholarly_writing"
    title = "Legal Scholarly Writing Agent"
    prompt_name = "scholarly_writing"
    kind = TaskKind.LLM_ANALYTICAL
    duties = (
        "develop manuscript structure",
        "synthesise the literature into argument",
        "draft proposals and legal analysis",
        "produce referenced sections from the evidence ledger",
        "maintain citation consistency",
        "preserve the researcher's style where genuine samples were approved",
    )

    def run(self, payload: dict | None = None) -> AgentOutput:
        payload = payload or {}
        style = self.style_profile()
        citation_style = payload.get("citation_style", self.project.settings_overrides.get(
            "citation_style", "OSCOLA"))
        rows = ledger_rows(self.session, self.project_id)
        if not rows:
            self.add_limitation("the evidence ledger is empty; no section can be drafted without "
                                "invention, so nothing was written")
            return self.emit({"outline": [h for h, _, _ in OUTLINE], "sections": [],
                              "insufficient_evidence": True,
                              "message": "INSUFFICIENT_EVIDENCE: no claim/evidence rows exist"},
                             status="NO_DATA",
                             limitations=["drafting would require fabricating citations"])

        if str(payload.get("mode") or "draft").lower() == "revise":
            return self._revise(payload, style, citation_style, rows)

        allowed = {r["claim_id"] for r in rows if r["claim_id"]}
        unsettled = unsettled_claims(rows)
        ledger_block = _ledger_block(rows)
        target = payload.get("section") or ""
        outline = self._outline(payload)
        research_questions = self._research_question_lines()
        thesis = _one_line(self.project.thesis_statement) or "(no thesis recorded yet)"

        drafted: list[dict] = []
        scaffold_only: list[dict] = []
        status = "DETERMINISTIC"
        last_result = None
        requested = [o for o in outline if not target or _norm(o["heading"]) == _norm(target)]
        context = [o["heading"] for o in outline if o not in requested]
        for item in requested:
            spine = self._spine(item["heading"], rows)
            result = self.ask({
                "section_title": item["heading"],
                "word_target": item.get("words", 1200),
                "spine": spine,
                "ledger": ledger_block,
                "style": style.get("description", "(no approved writing sample)"),
                "citation_style": citation_style,
                "thesis": thesis,
                "research_questions": research_questions,
                "context": ", ".join(context) or "(this is the opening section)",
                "previous_draft": "",
                "revision_requests": "",
            }, includes_manuscript_text=bool(payload.get("includes_manuscript_text")))
            last_result = result
            if result.ok and (result.data.get("prose") or "").strip():
                status = "LLM_ENRICHED"
                prose, violations = fence_citations(result.data["prose"], allowed, unsettled)
                drafted.append({
                    "heading": item["heading"], "purpose": item.get("purpose", ""),
                    "prose": prose,
                    "words": len(prose.split()),
                    "citations_used": sorted(set(CITATION_TOKEN.findall(prose))),
                    "citations_not_used": sorted(allowed - set(CITATION_TOKEN.findall(prose))),
                    "removed_unsupported_citations": violations,
                    "unsettled_citations_cited": sorted(set(FLAGGED_CITATION.findall(prose))),
                    "author_input_requests": UNSUPPRESSED.findall(prose),
                    "claims_lacking_evidence": result.data.get("claims_lacking_evidence", []),
                    "provenance": ProvenanceKind.AI_INFERENCE.value,
                    "requires_human_review": True,
                    "status": "DRAFT_UNREVIEWED",
                })
            else:
                self.add_limitation(result.fallback_reason
                                    or "no usable model output for this section")
                scaffold_only.append({
                    "heading": item["heading"],
                    "purpose": item.get("purpose", ""),
                    "planned_paragraphs": spine,
                    "ledger_backing": [{"claim": r["claim_id"], "source": r["source_code"],
                                         "pinpoint": r["pinpoint"],
                                         "verification": r["claim_verification_status"]}
                                        for r in rows if r["claim_id"] in
                                        {c for c in _spine_codes(spine)}][:20],
                    "prose": "",
                    "status": "SCAFFOLD_ONLY_NO_PROSE_GENERATED",
                })

        abstract, keywords = self._abstract_and_keywords(drafted, scaffold_only, rows, outline)
        version = self._persist(drafted, scaffold_only, citation_style, outline=outline,
                                abstract=abstract, keywords=keywords, target=target)
        out = {
            "outline": outline,
            "word_allocation": [{"heading": o["heading"], "planned_words": o.get("words", 0)}
                                for o in outline],
            "citation_style": citation_style,
            "style_profile": style,
            "sections_drafted": drafted,
            "sections_scaffolded": scaffold_only,
            "abstract": abstract,
            "abstract_provenance": "deterministic_from_recorded_claims_and_outline",
            "keywords": keywords,
            "manuscript_id": version.id,
            "version": version.version,
            "ledger_rows_available": len(rows),
            "unverified_rows": sum(1 for r in rows
                                   if r["claim_verification_status"] != "VERIFIED"),
            "insufficient_evidence": False,
            "note": ("drafted prose is a machine hypothesis. It is not the researcher's argument "
                     "until reviewed, and any [AUTHOR INPUT NEEDED] marker marks a place where "
                     "the evidence ledger could not carry the sentence."),
        }
        record_decision(self.session, self.project_id, stage=StageId.MANUSCRIPT_DRAFTING,
                        decision=f"drafted {len(drafted)} section(s), scaffolded "
                                 f"{len(scaffold_only)} section(s) from {len(rows)} ledger row(s) "
                                 f"as manuscript version {version.version}",
                        rationale="Sections without ledger support are scaffolded rather than "
                                  "written, to avoid invented citations.",
                        decided_by="scholarly_writing")
        return self.emit(out, status=status, result=last_result,
                         limitations=[
                             "no citation was created by the model: only claim codes present in "
                             "the ledger could be used",
                             "a citation to a claim no human has settled is flagged with its "
                             "verification state in the prose, not presented as checked",
                             "the abstract is composed from recorded claims and the outline; it "
                             "makes no claim the ledger does not already contain",
                             "final manuscript approval (FINAL_MANUSCRIPT) remains a human gate",
                         ])

    # ---------------------------------------------------------- outline / Qs

    def _outline(self, payload: dict) -> list[dict]:
        """The adaptive outline: a supplied one, or the house structure scaled to the project.

        A supplied outline is honoured section for section. Otherwise the default structure is
        used, research questions are attached to the analysis section, and the allocation is
        scaled when the project records a target length. Nothing here invents a section the
        project has no material for: an empty section becomes a scaffold later, not prose.
        """
        items: list[dict] = []
        for entry in payload.get("outline") or []:
            if isinstance(entry, str) and entry.strip():
                items.append({"heading": entry.strip()[:240], "purpose": "", "words": 1200})
            elif isinstance(entry, dict):
                heading = _one_line(entry.get("heading") or entry.get("title")
                                    or entry.get("section"))
                if heading:
                    try:
                        words = int(entry.get("words") or entry.get("word_target") or 1200)
                    except (TypeError, ValueError):
                        words = 1200
                    items.append({"heading": heading[:240],
                                  "purpose": _one_line(entry.get("purpose")
                                                       or entry.get("detail")),
                                  "words": max(150, words)})
        if not items:
            items = [{"heading": h, "purpose": p, "words": w} for h, p, w in OUTLINE]
        questions = self._research_question_lines()
        if questions:
            attached = "; ".join(questions[:8])
            for item in items:
                if item["heading"].lower().startswith(("analysis", "discussion")):
                    item["purpose"] = (item["purpose"] + " Answer: " + attached).strip()
        target_words = _target_words(self.project)
        total = sum(item["words"] for item in items) or 1
        if target_words and target_words != total:
            factor = target_words / total
            for item in items:
                item["words"] = max(150, int(round(item["words"] * factor)))
        return items

    def _research_question_lines(self) -> list[str]:
        rows = list(self.session.scalars(
            select(models.ResearchQuestion)
            .where(models.ResearchQuestion.project_id == self.project_id)
            .order_by(models.ResearchQuestion.priority, models.ResearchQuestion.code)
        ).all())
        return [f"{r.code}: {_one_line(r.question)[:260]}" for r in rows if _one_line(r.question)]

    def _abstract_and_keywords(self, drafted: list[dict], scaffold: list[dict],
                               rows: list[dict], outline: list[dict]) -> tuple[str, list[str]]:
        """Compose an abstract and keywords from what the records already say.

        No model writes this abstract, so it cannot introduce a finding. It states the problem,
        the working thesis, the findings the ledger records (attributed to the draft, not to the
        world), the shape of the article and the fact that machine-derived claims await the
        author's verification.
        """
        sentences: list[str] = []
        problem = _one_line(self.project.research_problem)
        title = _one_line(self.project.title)
        if problem:
            sentences.append(problem.rstrip(".") + ".")
        elif title:
            sentences.append(f"This article examines {title.rstrip('.')}.")
        thesis = _one_line(self.project.thesis_statement)
        if thesis:
            sentences.append(f"The working thesis is that {thesis.rstrip('.')}.")
        used = {code for item in drafted for code in item.get("citations_used", [])}
        findings = [r for r in rows if r["claim_id"] and r["claim_text"]]
        findings.sort(key=lambda r: (0 if r["claim_id"] in used else 1,
                                     -int(bool(r["supporting_count"]))))
        for row in findings[:3]:
            sentences.append("The draft's evidence ledger records that "
                             + _one_line(row["claim_text"]).rstrip(".") + ".")
        source_count = len({r["source_code"] for r in rows if r["source_code"]})
        verified = sum(1 for r in rows if r["claim_verification_status"] == "VERIFIED")
        sentences.append(
            f"The argument is organised in {len(outline)} sections, drawing on {source_count} "
            f"located source(s) and {len(rows)} ledger row(s), of which {verified} "
            f"{'is' if verified == 1 else 'are'} verified by the author."
        )
        if scaffold:
            sentences.append(f"{len(scaffold)} section(s) the ledger cannot yet support are left "
                             "as marked scaffolds rather than written through.")
        if verified < len(rows):
            sentences.append("Claims the author has not yet verified remain marked as "
                             "machine-derived in the manuscript.")
        abstract = " ".join(s.strip() for s in sentences if s.strip())
        words = abstract.split()
        if len(words) > 260:
            abstract = " ".join(words[:260]).rstrip(",;:") + "."
        return abstract, self._keywords(abstract, outline, drafted)

    def _keywords(self, abstract: str, outline: list[dict], drafted: list[dict]) -> list[str]:
        base = [_one_line(k)[:80] for k in (self.project.keywords or []) if _one_line(k)]
        hay = " ".join([self.project.title or "", abstract]
                       + [o["heading"] for o in outline]
                       + [d.get("purpose", "") for d in drafted])
        counts: dict[str, int] = {}
        for token in _WORD.findall(hay):
            low = token.lower()
            if len(low) < 4 or low in _STOPWORDS:
                continue
            counts[low] = counts.get(low, 0) + 1
        derived = [w for w, _n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
                   if w not in {b.lower() for b in base}]
        out = list(dict.fromkeys(base))
        for word in derived:
            if len(out) >= 8:
                break
            out.append(word)
        return out[:8]

    def _revise(self, payload: dict, style: dict, citation_style: str,
                rows: list[dict]) -> AgentOutput:
        """Apply review feedback to prose sections, preserving the prior version.

        A section is only rewritten when a model actually returns usable prose. If nothing can
        be rewritten, no new version is created: a copied version labelled ``REVISED`` would be
        a false record of work that did not happen. Every rewritten section carries the review
        items it was asked to address, and the previous version remains untouched.
        """
        latest = self.session.scalars(
            select(models.ManuscriptVersion)
            .where(models.ManuscriptVersion.project_id == self.project_id)
            .order_by(models.ManuscriptVersion.version.desc(), models.ManuscriptVersion.id.desc())
        ).first()
        if latest is None or not (latest.sections or []):
            self.add_limitation("no manuscript version exists to revise")
            return self.emit({"revised": False, "reason": "no manuscript version exists"},
                             status="NO_DATA")

        requests = _revision_requests(payload.get("revision_items") or [])
        if not requests:
            return self.emit({"revised": False, "reason": "no revision requests were supplied",
                              "manuscript_id": latest.id, "version": latest.version},
                             status="DETERMINISTIC",
                             limitations=["nothing was rewritten: the review raised no item to "
                                          "apply"])
        allowed = {r["claim_id"] for r in rows if r["claim_id"]}
        unsettled = unsettled_claims(rows)
        ledger_block = _ledger_block(rows)
        thesis = _one_line(self.project.thesis_statement) or "(no thesis recorded yet)"
        questions = self._research_question_lines()
        sections = sorted(latest.sections, key=lambda s: (s.ordinal, s.id))
        prose_sections = [s for s in sections if (s.content_markdown or "").strip()]
        wanted = {_norm(str(item.get("where") or item.get("section") or "")) for item in requests}
        wanted.discard("")
        chosen = [s for s in prose_sections
                  if not wanted or any(_norm(s.heading) in w or w in _norm(s.heading)
                                       for w in wanted)]
        if not chosen:
            chosen = prose_sections
        chosen = chosen[:8]
        request_block = "\n".join(
            f"- [{item.get('severity', 'medium')}] {_one_line(item.get('item') or item)[:400]}"
            for item in requests[:12])

        revised: dict[int, dict] = {}
        pending: list[dict] = []
        last_result = None
        status = "DETERMINISTIC"
        context = [s.heading for s in sections if s not in chosen]
        for section in chosen:
            result = self.ask({
                "section_title": section.heading,
                "word_target": max(300, int(section.word_count or 0)),
                "spine": self._spine(section.heading, rows),
                "ledger": ledger_block,
                "style": style.get("description", "(no approved writing sample)"),
                "citation_style": citation_style,
                "thesis": thesis,
                "research_questions": "\n".join(questions) or "(none recorded)",
                "context": ", ".join(context) or "(no other section)",
                "previous_draft": section.content_markdown,
                "revision_requests": request_block,
            }, includes_manuscript_text=True)
            last_result = result
            if result.ok and (result.data.get("prose") or "").strip():
                prose, violations = fence_citations(result.data["prose"], allowed, unsettled)
                revised[section.id] = {
                    "heading": section.heading, "prose": prose,
                    "citations_used": sorted(set(CITATION_TOKEN.findall(prose))),
                    "removed_unsupported_citations": violations,
                    "unsettled_citations_cited": sorted(set(FLAGGED_CITATION.findall(prose))),
                    "author_input_requests": UNSUPPRESSED.findall(prose),
                    "status": "REVISED_MACHINE_DRAFT",
                    "provenance": ProvenanceKind.AI_INFERENCE.value,
                    "requests": [item.get("item", "") for item in requests[:12]],
                    "model_used": getattr(result, "model", "") or self.settings.llm_backend,
                }
                status = "LLM_ENRICHED"
            else:
                pending.append({"heading": section.heading,
                                "reason": result.fallback_reason
                                or "no usable revision output"})
        if not revised:
            self.add_limitation("no section could be rewritten: " + "; ".join(
                f"{p['heading']}: {p['reason']}" for p in pending[:4]))
            return self.emit({
                "revised": False, "manuscript_id": latest.id, "version": latest.version,
                "sections_pending": pending,
                "revision_items": len(requests),
                "reason": "the model returned no usable revision for any prose section, so the "
                          "prior version is unchanged",
            }, status="DETERMINISTIC", result=last_result,
                limitations=["no new manuscript version was created; the checklist remains "
                             "open for the author"])

        version = self._copy_version(latest, label=f"revised-v{latest.version}",
                                     status="REVISED")
        for section in sections:
            change = revised.get(section.id)
            body = change["prose"] if change else (section.content_markdown or "")
            s = models.ManuscriptSection(
                manuscript_id=version.id, ordinal=section.ordinal, heading=section.heading,
                purpose=section.purpose, content_markdown=body,
                claim_codes=(change["citations_used"] if change else list(section.claim_codes or [])),
                source_ids=list(section.source_ids or []),
                word_count=len(body.split()),
                status=(change["status"] if change else str(section.status)),
                reviewer_notes=(
                    "Revised after machine peer review. Requests applied: "
                    + "; ".join(_one_line(x)[:180] for x in change["requests"][:6])
                    if change else (section.reviewer_notes or "")),
                generated_by=(self.name if change else section.generated_by),
                model_used=(change["model_used"] if change else section.model_used),
            )
            self.session.add(s)
        self.session.flush()

        drafted_like = [{"heading": c["heading"], "prose": c["prose"],
                         "citations_used": c["citations_used"], "purpose": ""}
                        for c in revised.values()]
        abstract, keywords = self._abstract_and_keywords(
            drafted_like, [], rows, [{"heading": s.heading} for s in sections])
        version.abstract = abstract
        version.keywords = keywords
        version.word_count = sum(int(s.word_count or 0) for s in version.sections)
        self.session.flush()
        record_decision(self.session, self.project_id, stage=StageId.PEER_REVIEW,
                        decision=(f"revised {len(revised)} of {len(prose_sections)} prose "
                                  f"section(s) into manuscript version {version.version}"),
                        rationale="Revision preserves the reviewed version; unapplied items "
                                  "remain listed for the author.",
                        decided_by="scholarly_writing")
        return self.emit({
            "revised": True,
            "manuscript_id": version.id,
            "version": version.version,
            "prior_version": latest.version,
            "sections_revised": len(revised),
            "sections_pending": pending,
            "revision_items": len(requests),
            "abstract": abstract,
            "keywords": keywords,
            "note": "the reviewed version is untouched; this is a new version labelled REVISED. "
                    "The author still decides what becomes final.",
        }, status=status, result=last_result,
            limitations=["revisions are machine drafts; a named human still calls a version final"])

    # ------------------------------------------------------------- submethods

    def style_profile(self) -> dict:
        samples = list(self.session.scalars(
            select(models.WritingSample).where(
                models.WritingSample.project_id == self.project_id,
                models.WritingSample.approved_for_style.is_(True))
        ).all())
        if not samples:
            return {"available": False,
                    "description": "no approved writing sample: default scholarly register",
                    "note": "style is not imitated from any third-party author"}
        sentences = []
        for s in samples:
            sentences += [t for t in re.split(r"(?<=[.!?])\s+", s.text) if t.strip()]
        lengths = [len(t.split()) for t in sentences] or [0]
        first_person = sum(1 for t in sentences if re.search(r"\b(I|we|our)\b", t)) / max(1, len(sentences))
        passive = sum(1 for t in sentences
                      if re.search(r"\b(is|are|was|were|been|being)\s+\w+ed\b", t)) / max(1, len(sentences))
        features = {
            "samples": len(samples),
            "mean_sentence_words": round(mean(lengths), 1),
            "sentence_length_range": [min(lengths), max(lengths)],
            "first_person_rate": round(first_person, 3),
            "passive_rate": round(passive, 3),
            "typical_hedging": bool(re.search(r"\b(may|might|suggests|appears|arguably)\b",
                                              " ".join(sentences), re.I)),
        }
        description = (
            f"Author's own approved samples ({len(samples)}): mean sentence length "
            f"{features['mean_sentence_words']} words, first person in "
            f"{round(first_person * 100)}% of sentences, hedged claims: "
            f"{'yes' if features['typical_hedging'] else 'no'}. Match this register; do not "
            f"imitate any other author."
        )
        for s in samples:
            if s.features != features:
                s.features = features
        self.session.flush()
        return {"available": True, "features": features, "description": description,
                "labels": [s.label for s in samples]}

    def _spine(self, heading: str, rows: list[dict]) -> list[str]:
        """Ordered claim codes the section may rest on, chosen from the ledger."""
        pick = [r for r in rows if r["claim_id"]]
        keywords = [w for w in _norm(heading).split() if len(w) > 4]
        scored = []
        for r in pick:
            hay = _norm(" ".join(filter(None, [r["claim_text"], r["statute_ref"],
                                               r["case_ref"], r["title"]])))
            score = sum(1 for k in keywords if k in hay)
            score += 1 if r["supporting_count"] else -1
            score += 0.5 if r["pinpoint"] else 0
            if str(heading).lower().startswith("limitation"):
                score += 0 if r["supporting_count"] else 2
            scored.append((score, r))
        scored.sort(key=lambda x: -x[0])
        chosen = [r for _s, r in scored[:10] if _s > 0] or [r for _s, r in scored[:6]]
        seen, ordered = set(), []
        for r in chosen:
            if r["claim_id"] in seen:
                continue
            seen.add(r["claim_id"])
            ordered.append(f"{r['claim_id']}: {r['claim_text'][:220]} "
                           f"[{r['source_code'] or 'no source'}"
                           f"{'; ' + r['pinpoint'] if r['pinpoint'] else ''}"
                           f"; {r['claim_verification_status']}]")
        return ordered

    def _persist(self, drafted: list[dict], scaffold: list[dict], citation_style: str, *,
                 outline: list[dict], abstract: str, keywords: list[str],
                 target: str = "") -> models.ManuscriptVersion:
        """Write the draft as a new immutable version (or fill the empty first version).

        A version that already carries prose is never appended to. Re-running the draft step
        creates version n+1, so a reader can always see what the earlier run produced. When a
        single section is redrafted, the other sections are copied forward unchanged.
        """
        s = self.session
        latest = s.scalars(
            select(models.ManuscriptVersion)
            .where(models.ManuscriptVersion.project_id == self.project_id)
            .order_by(models.ManuscriptVersion.version.desc(), models.ManuscriptVersion.id.desc())
        ).first()
        empty_first = (latest is not None and not (latest.body_markdown or "").strip()
                       and not (latest.sections or []))
        if empty_first:
            version = latest
            version.label = version.label or f"draft-{version.version}"
        else:
            number = int(latest.version if latest else 0) + 1
            version = models.ManuscriptVersion(
                project_id=self.project_id, version=number, label=f"draft-{number}",
                title=self.project.title, citation_style=citation_style,
                generated_by=self.name, model_used=self.settings.llm_backend,
                status="DRAFT", approval_state=ApprovalState.PENDING,
                outline=[{"heading": o["heading"], "purpose": o.get("purpose", ""),
                          "planned_words": o.get("words", 0)} for o in outline])
            s.add(version)
            s.flush()

        prior = {_norm(sec.heading): sec for sec in ((latest.sections or []) if target else [])}
        fresh = {_norm(item["heading"]): item for item in drafted + scaffold}
        headings: list[str] = [o["heading"] for o in outline]
        headings += [item["heading"] for item in drafted + scaffold
                     if _norm(item["heading"]) not in {_norm(h) for h in headings}]
        ordinal = 0
        for heading in headings:
            key = _norm(heading)
            item = fresh.get(key)
            old = prior.get(key)
            if item is None and old is None:
                continue
            ordinal += 1
            if item is not None:
                body = item.get("prose") or _scaffold_md(item)
                codes = (item.get("citations_used")
                         or _spine_codes(item.get("planned_paragraphs", [])))
                s.add(models.ManuscriptSection(
                    manuscript_id=version.id, ordinal=ordinal, heading=item["heading"],
                    purpose=item.get("purpose", ""), content_markdown=body,
                    claim_codes=list(codes), source_ids=[],
                    word_count=len(body.split()), status="DRAFT_UNREVIEWED",
                    generated_by=self.name,
                    model_used=(self.settings.llm_backend if item.get("prose")
                                else "deterministic")))
            else:
                s.add(models.ManuscriptSection(
                    manuscript_id=version.id, ordinal=ordinal, heading=old.heading,
                    purpose=old.purpose, content_markdown=old.content_markdown,
                    claim_codes=list(old.claim_codes or []),
                    source_ids=list(old.source_ids or []),
                    word_count=old.word_count, status=old.status,
                    reviewer_notes=old.reviewer_notes,
                    generated_by=old.generated_by, model_used=old.model_used))
        version.abstract = abstract
        version.keywords = list(keywords)
        version.citation_style = citation_style
        version.title = version.title or self.project.title
        version.status = "DRAFT"
        version.approval_state = ApprovalState.PENDING
        version.generated_by = self.name
        version.model_used = self.settings.llm_backend
        s.flush()
        version.word_count = sum(int(sec.word_count or 0) for sec in (version.sections or []))
        s.flush()
        return version

    def _copy_version(self, prior: models.ManuscriptVersion, *, label: str,
                      status: str) -> models.ManuscriptVersion:
        """An empty new version shell with the prior plan carried forward, never its sections."""
        version = models.ManuscriptVersion(
            project_id=self.project_id, version=int(prior.version or 0) + 1, label=label,
            kind=prior.kind, title=prior.title, citation_style=prior.citation_style,
            outline=list(prior.outline or []), generated_by=self.name,
            model_used=self.settings.llm_backend, status=status,
            approval_state=ApprovalState.PENDING)
        self.session.add(version)
        self.session.flush()
        return version


class JournalDiscovery(Agent):
    name = "journal_discovery"
    title = "Journal Discovery and Publication Agent"
    prompt_name = "journal_discovery"
    kind = TaskKind.LLM_ANALYTICAL
    duties = (
        "discover appropriate legal journals",
        "match outlets to the actual manuscript",
        "verify identity and ISSN",
        "check indexing against the official database",
        "review editorial board, peer-review policy, charges and guidelines",
        "flag questionable publication claims",
        "produce a ranked shortlist and submission package",
    )

    def run(self, payload: dict | None = None) -> AgentOutput:
        payload = payload or {}
        journals = list(self.session.scalars(
            select(models.Journal).where(models.Journal.project_id == self.project_id)
        ).all())
        if not journals:
            self.add_limitation("no journal candidates recorded; discovery step has not run")
            return self.emit({"shortlist": [], "insufficient_evidence": True,
                              "message": "INSUFFICIENT_EVIDENCE: no journal candidate has been "
                                         "fetched or entered"},
                             status="NO_DATA",
                             limitations=["no outlet may be recommended without a verified "
                                          "record of its own site"])

        profile = self._manuscript_profile()
        scored = [self._score(j, profile) for j in journals]
        scored.sort(key=lambda r: -r["match_score"])
        for rank, row in enumerate(scored[:10], start=1):
            journal = next(j for j in journals if j.code == row["code"])
            record_assessment(self.session, journal, row, project_id=self.project_id,
                              stage="agent_ranked", text_hash=row["text_hash"],
                              manuscript="profile", position=rank,
                              actor="journal_discovery_agent", actor_kind="AGENT")
            journal.match_score = row["match_score"]
            journal.match_rationale = row["rationale"]
            journal.shortlisted_rank = rank if row["verdict"] != "exclude" else None
        self.session.flush()

        result = self.ask({
            "profile": profile,
            "journals": "\n".join(
                f"{j.code} | {j.title[:90]} | {j.publisher[:50]} | "
                f"ISSN={j.issn_electronic or j.issn_print or 'none'} | "
                f"indexing={_indexing_state(j)} | APC={j.APC_amount or 'unstated'} | "
                f"scope={(j.scope or '')[:200]}" for j in journals[:25]),
        })
        status = "DETERMINISTIC"
        model_shortlist = []
        if result.ok and result.data:
            status = "LLM_ENRICHED"
            model_shortlist = self._check_flags(result.data.get("shortlist", []), scored)
        else:
            self.add_limitation(result.fallback_reason
                                or "no model backend: ranking is the deterministic score only")

        warnings = [self._warnings(j) for j in journals]
        out = {
            "counts": {"candidates": len(journals),
                       "with_verified_issn": sum(1 for j in journals
                                                 if j.issn_electronic or j.issn_print),
                       "indexing_verified": sum(1 for j in journals
                                                if any(c.get("verified") for c in
                                                       (j.indexing_checks or []))),
                       "apc_verified": sum(1 for j in journals if j.APC_verified),
                       "red_flagged": sum(1 for j in journals if j.red_flags)},
            "manuscript_profile": profile,
            "shortlist": scored[:10],
            "model_shortlist": model_shortlist,
            "warning_signs": [w for w in warnings if w],
            "excluded": [r for r in scored if r["verdict"] == "exclude"],
            "submission_preparation": {
                "requires_gate": [ApprovalGate.FINAL_MANUSCRIPT.value,
                                  ApprovalGate.JOURNAL_SELECTION.value,
                                  ApprovalGate.CONTACT_EDITOR.value,
                                  ApprovalGate.SUBMIT_PAPER.value,
                                  ApprovalGate.MAKE_PAYMENT.value],
                "statement": "no submission, letter or payment is performed by this platform",
            },
            "insufficient_evidence": False,
        }
        record_decision(self.session, self.project_id, stage=StageId.JOURNAL_DISCOVERY,
                        decision=f"ranked {len(scored)} candidate outlet(s); "
                                 f"{out['counts']['indexing_verified']} with a recorded indexing check",
                        rationale="Indexing is reported only as the check that was actually run "
                                  "against the official database.",
                        decided_by="journal_discovery")
        return self.emit(out, status=status, result=result if status == "LLM_ENRICHED" else None,
                         limitations=[
                             "indexing status reflects the checks stored on each row; an "
                             "unverified claim stays unverified",
                             "UGC-CARE listing is a catalogue entry, not approval, accreditation "
                             "or endorsement by any government body",
                             "APC figures are as recorded on the journal's own page and must be "
                             "re-read before any payment decision",
                         ])

    # ------------------------------------------------------------- submethods

    def _manuscript_profile(self) -> dict:
        version = self.session.scalars(
            select(models.ManuscriptVersion)
            .where(models.ManuscriptVersion.project_id == self.project_id)
            .order_by(models.ManuscriptVersion.id.desc())
        ).first()
        sources = self.sources(limit=40)
        venues = [s.venue for s in sources if s.venue]
        return {
            "title": self.project.title,
            "exists": version is not None,
            "abstract": (version.abstract if version else self.project.abstract)[:1200],
            "keywords": list(self.project.keywords or [])[:20],
            "jurisdiction": self.project.jurisdiction,
            "comparators": list(self.project.comparator_jurisdictions or []),
            "word_count": version.word_count if version else 0,
            "citation_style": version.citation_style if version else "OSCOLA",
            "venue_signal": sorted(set(v[:60] for v in venues))[:10],
            "claims": len(self.claims()),
            "verified_claims": sum(1 for c in self.claims()
                                   if c.verification_status == VerificationStatus.VERIFIED),
        }

    def _score(self, j: models.Journal, profile: dict) -> dict:
        preferences = dict((self.project.settings_overrides or {}).get(
            "journal_preferences") or {})
        remaining = remaining_budget_inr(self.session, self.project_id)
        text = " ".join([profile["title"], profile["abstract"]])
        scored = score_journal(
            j,
            subjects=list(profile["keywords"]),
            jurisdictions=[profile["jurisdiction"]] + list(profile["comparators"]),
            text=text,
            word_count=profile["word_count"] or len(text.split()),
            kind="LAW_REVIEW_ARTICLE",
            venue_signal=list(profile["venue_signal"]),
            preferences=preferences,
            remaining=remaining,
        )
        score = scored["score"]
        red_flags = list(j.red_flags or [])
        verdict = "exclude" if red_flags and j.legitimacy_state in ("QUESTIONABLE", "SUSPECT") else (
            "consider" if score >= 50 else "weak fit")
        return {
            "code": j.code, "title": j.title[:180], "publisher": j.publisher[:120],
            "issn": j.issn_electronic or j.issn_print or "",
            "match_score": score,
            "components": scored["components"],
            "weights": dict(MATCH_WEIGHTS),
            "flags": scored["flags"],
            "indexing_state": _indexing_state(j),
            "apc": j.APC_amount or "not stated on the record",
            "apc_verified": bool(j.APC_verified),
            "peer_review_basis": (j.peer_review_basis or "not recorded")[:220],
            "guidelines_url": j.author_guidelines_url,
            "red_flags": red_flags,
            "weaknesses": list(j.weaknesses or []),
            "verdict": verdict,
            "rationale": scored["rationale"][:4000],
            # Kept so the archived assessment names the exact text this score came from.
            "text_hash": assessment_text_hash(text),
        }

    def _check_flags(self, model_rows: list[dict], scored: list[dict]) -> list[dict]:
        """Refuse any model upgrade of an unverified indexing claim."""
        by_code = {r["code"]: r for r in scored}
        kept = []
        for row in model_rows or []:
            code = str(row.get("journal", "")).upper()
            base = by_code.get(code)
            if base is None:
                self.add_limitation(f"model referenced unknown journal {code!r}; dropped")
                continue
            flag = str(row.get("indexing_statement", "")).lower()
            if "verified" in flag and base["indexing_state"].startswith("unverified"):
                row["indexing_statement"] = "unverified"
                self.add_limitation(f"corrected indexing claim for {code}: no verification check "
                                    "is recorded")
            kept.append(row)
        return kept

    def _warnings(self, j: models.Journal) -> dict | None:
        notes = []
        if not (j.issn_electronic or j.issn_print):
            notes.append("no ISSN recorded — identity not established")
        if j.indexing_claims and not j.indexing_checks:
            notes.append("journal claims indexing but no check against the official database is "
                         "recorded")
        if (j.APC_amount or "").strip() and not j.APC_verified:
            notes.append("publication charge stated but not verified from the journal's own page")
        if j.ugc_care_note and "approval" in j.ugc_care_note.lower():
            notes.append("UGC-CARE wording must describe a catalogue entry, not approval")
        if not (j.editorial_board_url or "").strip():
            notes.append("editorial board page not captured")
        if not j.peer_review_policy:
            notes.append("peer-review policy not recorded")
        if not notes:
            return None
        return {"code": j.code, "title": j.title[:120], "issues": notes}


def _indexing_state(j: models.Journal) -> str:
    checks = j.indexing_checks or []
    if not checks:
        return "unverified: no check recorded" if j.indexing_claims else "not stated"
    if all(c.get("verified") for c in checks):
        return "verified: " + ", ".join(
            f"{c.get('database', '?')} ({str(c.get('checked_at', ''))[:10]})" for c in checks[:4])
    return "partially verified: " + "; ".join(
        f"{c.get('database', '?')}={c.get('state', 'unknown')}" for c in checks[:4])


def fence_citations(prose: str, allowed: set[str],
                    unsettled: dict[str, str] | None = None) -> tuple[str, list[str]]:
    """Replace any claim code that is not in the ledger with an author-input request.

    A code the ledger *does* hold is kept: deleting a real reference would misrepresent the record.
    But when no person has settled that claim, the citation is followed by the state it is actually
    in. `LRAI-PRD-003`'s guardrail is that AI confidence never becomes human verification, and a bare
    `CLM-0014` in machine-drafted prose reads exactly like a checked one. The marker reuses the
    `[UNVERIFIED …]` family that ``UNSUPPRESSED`` already collects, so it reaches the researcher
    through the channel the UI has always shown.

    Re-running is safe: a marker sitting after a code is consumed and rewritten from the current
    row, so a claim verified between passes loses its flag instead of accumulating two.
    """
    removed: list[str] = []
    states = unsettled or {}

    def repl(match: re.Match) -> str:
        code = match.group(0).split(" ", 1)[0]
        if code not in allowed:
            removed.append(code)
            return "[AUTHOR INPUT NEEDED: no ledger entry for " + code + "]"
        status = states.get(code)
        return code if status is None else f"{code} {UNSETTLED_MARKER.format(status=status)}"

    return CITATION_OR_MARKER.sub(repl, prose), removed


def unsettled_claims(rows: list[dict]) -> dict[str, str]:
    """Ledger claim codes whose state no person recorded, mapped to that state for the marker."""
    settled = {str(member.value) for member in HUMAN_ONLY_STATUSES}
    out: dict[str, str] = {}
    for row in rows:
        code = str(row.get("claim_id") or "")
        status = str(row.get("claim_verification_status") or "")
        if code and status not in settled:
            out[code] = status or "UNRECORDED"
    return out


def _ledger_block(rows: list[dict], limit: int = 60) -> str:
    lines = []
    for r in rows[:limit]:
        lines.append(
            f"{r['claim_id']} | {r['claim_verification_status']} | {r['claim_text'][:200]} | "
            f"source={r['source_code']} \"{r['title']}\" ({r['year'] or 'n.d.'}) "
            f"{r['authors'][:60]} | pinpoint={r['pinpoint'] or 'NONE'} | "
            f"relation={r['relation'] or 'no evidence attached'}")
    return "\n".join(lines) if lines else "(no ledger rows)"


def _spine_codes(spine: list[str]) -> list[str]:
    return [m for line in spine for m in CITATION_TOKEN.findall(str(line))]


def _scaffold_md(item: dict) -> str:
    lines = ["*Structure only — no prose generated because the ledger cannot yet support it.*", ""]
    if item.get("purpose"):
        lines += [f"Purpose: {item['purpose']}", ""]
    for entry in item.get("planned_paragraphs", []) or []:
        lines.append(f"- {entry}")
    if item.get("ledger_backing"):
        lines += ["", "Available evidence:"]
        for row in item["ledger_backing"][:12]:
            lines.append(f"- {row['claim']} ← {row['source']}"
                         f"{' @ ' + str(row['pinpoint']) if row['pinpoint'] else ''} "
                         f"({row['verification']})")
    return "\n".join(lines)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", " ", (text or "").lower())


def _one_line(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _target_words(project: models.ResearchProject) -> int:
    """A recorded manuscript length, if the project has one. No default is invented."""
    overrides = project.settings_overrides or {}
    for key in ("target_word_count", "target_words", "manuscript_word_target"):
        try:
            value = int(overrides.get(key) or 0)
        except (TypeError, ValueError):
            continue
        if 2000 <= value <= 60000:
            return value
    return 0


def _revision_requests(items: list) -> list[dict]:
    out: list[dict] = []
    for item in items or []:
        if isinstance(item, dict):
            text = _one_line(item.get("item") or item.get("text") or item.get("message")
                             or item.get("fix"))
            if not text:
                continue
            out.append({"item": text[:600], "severity": str(item.get("severity") or "medium"),
                        "where": _one_line(item.get("where") or item.get("section")
                                           or item.get("location")),
                        "fix": _one_line(item.get("fix"))[:600]})
        elif isinstance(item, str) and item.strip():
            out.append({"item": _one_line(item)[:600], "severity": "medium",
                        "where": "", "fix": ""})
    return out[:20]
