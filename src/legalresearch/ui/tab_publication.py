"""Tab 13 - Publication: what was packaged, what was never transmitted, what a human must do.

There is deliberately no send path in this view. `journals.shortlist.prepare_submission_package`
writes files into the export directory and opens the human gates; `refuse_auto_submission`
is what any request to transmit raises, and this tab never asks for one. What the tab does
offer is the recorded state — package contents, compliance gaps, gate decisions, and a
place to write down a submission the researcher made by hand elsewhere.

The originality/overlap assessment is rendered here too: it is a pre-submission reading of
the draft, and it is not a research-gap register (that is tab 9).
"""
from __future__ import annotations

from pathlib import Path

import streamlit as st

from legalresearch.ui import approvals, common
from legalresearch.ui.tab_originality import render_originality


def render_publication(session, project) -> None:
    from legalresearch.db import models
    from legalresearch.journals import shortlist

    submissions = sorted(common.read_rows(session, models.PublicationSubmission, project.id, order="id",
                                          limit=200), key=lambda s: s.id, reverse=True)
    _transmittal_statement(session, project, submissions, shortlist)
    _package_table(session, project, submissions)
    _package_detail(session, project, submissions)
    _prepare_form(session, project, shortlist)
    _gates(session, project)
    _human_steps(session, project, submissions)
    _record_form(session, project, submissions)
    _readiness(session, project)

    st.markdown("### Originality and overlap assessment")
    st.caption("This is the originality engine's reading of the draft against the collected library. It sits here "
               "because it is a pre-submission judgement. It is not the research-gap register (tab 9), and the "
               "platform issues no certificate of originality.")
    render_originality(session, project)


# --------------------------------------------------------------------------- nothing sent


def _transmittal_statement(session, project, submissions, shortlist) -> None:
    st.markdown("### Nothing has been transmitted")
    st.info(
        f"This project has {len(submissions)} prepared package(s). No manuscript has been sent, uploaded or emailed "
        "by this platform, no APC has been paid, and no editor has been contacted. The packager's own guard is "
        f"`NO_AUTO_SUBMISSION = {bool(shortlist.NO_AUTO_SUBMISSION)}`, and the only states a machine may leave a "
        f"package in are {', '.join(sorted(shortlist.ALLOWED_MACHINE_STATES))}."
    )
    if not submissions:
        st.caption("No package exists yet, so there is nothing to assert about it. Preparing one writes files into "
                   "the export directory and nothing else.")
    else:
        rows = []
        for sub in submissions:
            try:
                verdict = shortlist.assert_not_submitted(session, sub.id, action="verify")
                submitted = verdict.get("submitted")
                detail = (f"recorded as made by hand on {verdict.get('by_hand_on')}" if submitted
                          else (verdict.get("note") or ""))
            except PermissionError as exc:
                submitted = "refused"
                detail = str(exc)
            except Exception as exc:  # noqa: BLE001
                submitted = "error"
                detail = common.exception_text(exc)
            rows.append({
                "code": sub.code, "status": sub.status,
                "machine state allowed": common.cell(str(sub.status or "").upper() in shortlist.ALLOWED_MACHINE_STATES),
                "submitted?": common.cell(submitted),
                "service says": common.clip(detail, 240),
            })
        common.show_table(rows, ["code", "status", "machine state allowed", "submitted?", "service says"])
        st.caption("The last column is `shortlist.assert_not_submitted` speaking, verbatim. A row that claims to be "
                   "submitted without a human approval and a manually recorded date is refused by the service, and "
                   "that refusal is shown here rather than smoothed over.")
    audit = _transmittal_audit(session, project)
    if audit:
        st.markdown("**Audit trail of package events**")
        common.show_table(audit, ["id", "action", "entity_type", "entity_id", "created_at", "actor",
                                  "actor_kind", "after"])
        st.caption("Written by the packager itself: `transmitted: False` sits in the audit payload, and `actor_kind` "
                   "says whether an agent or a person wrote the row.")


def _transmittal_audit(session, project) -> list[dict]:
    from legalresearch.db import models

    try:
        rows = common.read_rows(session, models.AuditLog, project.id, order="id", limit=500)
    except Exception:  # noqa: BLE001 - an absent audit table is not an error worth a red box
        return []
    out = []
    for row in rows:
        action = str(getattr(row, "action", "") or "")
        if "submission" not in action and "package" not in action:
            continue
        out.append({
            "id": row.id, "action": action, "entity_type": row.entity_type or "—",
            "entity_id": row.entity_id or "—", "created_at": row.created_at,
            "actor": row.actor or "—", "actor_kind": row.actor_kind or "—",
            "after": common.clip(common.cell(common.redact(row.after or {})), 160),
        })
    return out[:40]


# --------------------------------------------------------------------------- packages


def _package_table(session, project, submissions) -> None:
    from legalresearch.db import models

    st.markdown("### Prepared packages")
    if not submissions:
        common.empty_state(
            "No submission package has been prepared.",
            "Nothing exists to submit: the packaging step (S36) has not run for a chosen venue, so the export "
            "directory holds no `submission_<code>/` folder for this project. This empty state does not imply a "
            "submission is pending anywhere.",
            "Rank the venues under Journals, then use 'Prepare a package' below.",
            "A pipeline run that reaches S36 writes exactly the same rows this form does.",
        )
        return
    journals = {j.id: j for j in common.read_rows(session, models.Journal, project.id, order="code", limit=300)}
    rows = []
    for sub in submissions:
        folder = Path(str(sub.package_path or ""))
        files = [p for p in folder.iterdir() if p.is_file()] if folder.is_dir() else []
        journal = journals.get(sub.journal_id)
        rows.append({
            "code": sub.code,
            "journal": common.clip(journal.title, 45) if journal else (f"#{sub.journal_id}" if sub.journal_id else "—"),
            "manuscript_id": sub.manuscript_id or "—",
            "status": common.status_phrase(sub.status),
            "gate on the row": str(sub.submission_approval_state),
            "approved_by": sub.approved_by or "nobody",
            "approved_at": common.cell(sub.approved_at),
            "submitted manually on": str(sub.submitted_manually_on) if sub.submitted_manually_on else "never",
            "reference": sub.submission_reference or "—",
            "word limit": sub.word_limit if sub.word_limit is not None else "not recorded",
            "checklist items": len(sub.checklist or []),
            "open compliance gaps": len(sub.compliance_gaps or []),
            "fees expected INR": sub.fees_expected_inr,
            "package on disk": common.cell(folder.is_dir()),
            "files": len(files),
        })
    common.show_table(rows, ["code", "journal", "manuscript_id", "status", "gate on the row", "approved_by",
                             "approved_at", "submitted manually on", "reference", "word limit", "checklist items",
                             "open compliance gaps", "fees expected INR", "package on disk", "files"])
    common.download_csv(rows, [k for k in rows[0] if k != "journal"], f"submissions_project_{project.id}.csv",
                        "Download the package register (CSV)")
    missing = [r["code"] for r in rows if r["package on disk"] == "no"]
    if missing:
        st.warning("Row recorded but the folder is not there: " + ", ".join(missing[:8]) +
                   ". The export directory was cleaned or the path moved; either way nothing was transmitted.")
    st.caption("`fees expected INR` is the APC estimate the packager read off the stored journal row. It is not an "
               "invoice and it has not been paid; payment is a separate human act behind MAKE_PAYMENT.")


def _package_detail(session, project, submissions) -> None:
    from legalresearch.db import models

    if not submissions:
        return
    journals = {j.id: j for j in common.read_rows(session, models.Journal, project.id, order="code", limit=300)}
    st.markdown("### Inside each package")
    for sub in submissions[:12]:
        with st.expander(f"{sub.code} · journal #{sub.journal_id} · {common.status_phrase(sub.status)}",
                         expanded=False):
            folder = Path(str(sub.package_path or ""))
            st.code(f"package directory: {folder}", language="text")
            if folder.is_dir():
                common.show_table([{"file": p.name, "bytes": p.stat().st_size}
                                   for p in sorted(folder.iterdir()) if p.is_file()], ["file", "bytes"])
                readme = folder / "README_DO_NOT_SUBMIT_AUTOMATICALLY.txt"
                if readme.exists():
                    with st.expander("The packager's own README", expanded=False):
                        try:
                            st.code(readme.read_text(encoding="utf-8")[:20000], language="text")
                        except Exception as exc:  # noqa: BLE001
                            st.error(f"Could not read the README: {common.exception_text(exc)}")
                else:
                    st.caption("No README file in this folder: it was not written by the packager, or it predates it.")
            else:
                st.caption("The folder is not on disk. The checklist below is what the row stored, not what exists "
                           "in the export directory.")

            st.markdown("**Checklist as stored — every box starts unchecked by design**")
            items = [c for c in (sub.checklist or []) if isinstance(c, dict)]
            if items:
                common.show_table([{
                    "id": c.get("id"), "done (recorded)": common.cell(c.get("done", False)),
                    "step": common.clip(c.get("text"), 200), "why it matters": common.clip(c.get("why"), 160),
                } for c in items], ["id", "step", "done (recorded)", "why it matters"])
                unchecked = [c for c in items if not c.get("done")]
                st.caption(f"{len(unchecked)} of {len(items)} step(s) are not marked done. The platform cannot know "
                           "whether you completed one, so it does not tick anything on your behalf.")
            else:
                st.caption("No checklist was stored with this row.")

            st.markdown("**Compliance gaps at package time**")
            gaps = sub.compliance_gaps or []
            if gaps:
                for g in gaps:
                    st.markdown(f"- {common.clip(g, 400)}")
            else:
                st.caption("None recorded. That means the packager found nothing to flag in the stored journal row — "
                           "it is not a clean bill of health for the venue.")

            common.kv_table([
                ("Formatting notes", common.clip(sub.formatting_notes, 500) or "—"),
                ("Word limit recorded", sub.word_limit if sub.word_limit is not None else "not recorded"),
                ("Fees expected", common.money(sub.fees_expected_inr)),
                ("Notes on the row", common.clip(sub.notes, 500) or "—"),
            ])
            if sub.cover_letter_markdown:
                with st.expander("Cover letter as stored", expanded=False):
                    st.markdown(sub.cover_letter_markdown)
                st.download_button(f"Download {sub.code} cover letter",
                                   data=sub.cover_letter_markdown.encode("utf-8"),
                                   file_name=f"{sub.code}_cover_letter.md", mime="text/markdown",
                                   key=f"dl_cover_{sub.id}")
            journal = journals.get(sub.journal_id)
            if journal is not None:
                st.caption(f"Venue: {journal.title} · {journal.publisher or 'publisher not recorded'} · "
                           f"legitimacy {journal.legitimacy_state} · verification {journal.verification_status} · "
                           f"selected for submission: {common.cell(journal.selected_for_submission)}")
            common.json_block({
                "submission_id": sub.id, "code": sub.code, "status": sub.status,
                "submission_approval_state": str(sub.submission_approval_state),
                "submitted_manually_on": str(sub.submitted_manually_on or ""),
                "submission_reference": sub.submission_reference,
                "package_path": sub.package_path, "transmitted_by_this_platform": False,
            }, label="Stored state of this row")


# --------------------------------------------------------------------------- preparation


def _prepare_form(session, project, shortlist) -> None:
    from legalresearch.config import get_settings
    from legalresearch.db import models
    from legalresearch.services import projects as project_svc

    st.markdown("### Prepare a package (local write only)")
    journals = sorted(common.read_rows(session, models.Journal, project.id, order="code", limit=300),
                      key=lambda j: (j.shortlisted_rank is None, j.shortlisted_rank or 0, j.code))
    versions = sorted(common.read_rows(session, models.ManuscriptVersion, project.id, order="version", limit=50),
                      key=lambda m: m.version, reverse=True)
    if not journals or not versions:
        common.empty_state(
            "Packaging needs both a venue and a manuscript on record.",
            f"Currently: {len(journals)} journal candidate(s), {len(versions)} manuscript version(s). The packager "
            "refuses to invent either one, so the form is not offered.",
            "Run journal discovery and ranking (S33–S35) under Journals, or assemble a version under Manuscript.",
        )
        return
    with st.form("pub_prepare"):
        c1, c2 = st.columns(2)
        jid = c1.selectbox(
            "Journal", [j.id for j in journals], key="pub_journal",
            format_func=lambda i: f"rank {next((j.shortlisted_rank or '—') for j in journals if j.id == i)} · "
                                  f"{common.clip(next(j.title for j in journals if j.id == i), 55)}",
        )
        mid = c2.selectbox(
            "Manuscript version", [m.id for m in versions], key="pub_manuscript",
            format_func=lambda i: f"v{next(m.version for m in versions if m.id == i)} · "
                                  f"{common.clip(next(m.title for m in versions if m.id == i), 40)}",
        )
        journal = next(j for j in journals if j.id == jid)
        out_dir = st.text_input("Write into", value=str(get_settings().export_dir), key="pub_outdir",
                                help="The packager writes submission_<code>/ inside this directory. Nothing is "
                                     "posted anywhere from it.")
        identities = st.text_input("Author identifiers to strip for the anonymised copy", key="pub_identity",
                                   placeholder="name, orcid, institutional email",
                                   help="The anonymisation pass is machine-made and says so inside the file it "
                                        "writes. An author still has to read that file before submitting.")
        st.caption(f"Choosing a venue is a human decision the packager cannot make: `selected_for_submission` stays "
                   f"{common.cell(journal.selected_for_submission)} and JOURNAL_SELECTION is opened for a person to "
                   "decide, not passed by this form.")
        submitted = st.form_submit_button(
            "Prepare the package on disk",
            help="Calls journals.shortlist.prepare_submission_package: writes files, opens the gate, never transmits.",
        )
    if not submitted:
        return
    result, err = common.attempt("prepare_submission_package", shortlist.prepare_submission_package, session,
                                 project.id, int(jid), int(mid), out_dir,
                                 author_identity=[x.strip() for x in identities.split(",") if x.strip()],
                                 default=None)
    if err:
        st.error(f"The service refused to prepare a package: {err}")
        try:
            session.rollback()
        except Exception:  # noqa: BLE001
            pass
        return
    st.success(f"{result.get('code')} written to {result.get('package_path')} "
               f"({len(result.get('files') or [])} file(s)).")
    common.attempt("audit", project_svc.audit, session, project.id, "ui.package_prepared",
                   "publication_submission", result.get("submission_id"),
                   after={"code": result.get("code"), "files": len(result.get("files") or []),
                          "transmitted": False}, actor="researcher", actor_kind="USER")
    ok, cerr = common.commit(session)
    if not ok:
        st.error(f"The files were written but the rows were not committed: {cerr}")
        return
    st.markdown(f"**{result.get('auto_submission')}**")
    if result.get("compliance_gaps"):
        st.warning("Unresolved at package time: " +
                   "; ".join(common.clip(g, 160) for g in result["compliance_gaps"]))
    if result.get("anonymisation_edits"):
        st.caption("Anonymisation claims to have removed: " +
                   "; ".join(str(e) for e in result["anonymisation_edits"][:10]) +
                   ". Machine-made, not guaranteed.")
    common.json_block({k: result.get(k) for k in ("code", "word_limit", "fees_expected_inr", "fee_note",
                                                 "submission_approval_state", "approval_gate", "checklist")},
                      collapsed=False, label="What the packager returned")


# --------------------------------------------------------------------------- gates


_GATE_MEANING = {
    "JOURNAL_SELECTION": "that a named person chose this venue from the ranked candidates",
    "FINAL_MANUSCRIPT": "that a named person accepts the draft as their own writing",
    "CONTACT_EDITOR": "that a named person decided to correspond with the editorial office",
    "SUBMIT_PAPER": "that a named person submitted the manuscript, through the journal's own portal",
    "MAKE_PAYMENT": "that a named person authorised an APC or other fee, paid outside this platform",
}


def _gates(session, project) -> None:
    from legalresearch.domain.enums import ApprovalGate

    st.markdown("### The human gates around publication")
    gates = [ApprovalGate.JOURNAL_SELECTION, ApprovalGate.FINAL_MANUSCRIPT, ApprovalGate.CONTACT_EDITOR,
             ApprovalGate.SUBMIT_PAPER, ApprovalGate.MAKE_PAYMENT]
    common.show_table([{
        "gate": g.value, "state": approvals.gate_status(session, project, g),
        "what a decision here authorises": _GATE_MEANING[g.value],
        "performed by this platform": "never",
    } for g in gates], ["gate", "state", "what a decision here authorises", "performed by this platform"])
    st.error("Approving SUBMIT_PAPER or MAKE_PAYMENT records that you have decided to submit or to pay. It does not "
             "do either: this view has no submit button, no payment call and no email path, and the service layer "
             "raises PermissionError if anything asks it to transmit.")
    waiting = approvals.pending(session, project, gates)
    if waiting:
        for a in waiting:
            with st.expander(f"Approval #{a.id} · {a.gate} · {common.clip(a.title, 60)}", expanded=True):
                st.markdown(f"**Detail:** {a.detail or '—'}")
                if a.payload:
                    common.json_block(a.payload, label="Payload")
                if approvals.render_decision_form(session, a, scope="publication"):
                    st.rerun()
    else:
        st.caption("No publication gate is pending. Preparing a package opens JOURNAL_SELECTION; the pipeline's "
                   "A-steps open the others when a run reaches them.")
    with st.expander("Decided gates", expanded=False):
        approvals.render_decided(session, project)


# --------------------------------------------------------------------------- human steps


def _human_steps(session, project, submissions) -> None:
    from legalresearch.config import get_settings

    st.markdown("### What a human has to do next")
    st.markdown(
        "1. **Read the anonymised manuscript** in the package folder. The anonymisation pass is machine-made and "
        "says so in its own header; an author has to check that nothing identifying survives.\n"
        "2. **Confirm the venue from primary sources**: the ISSN International Centre record, the journal's own "
        "author guidelines, its publication-ethics page and its UGC-CARE position. Index membership left "
        "NOT_CHECKED on the journal row has to be checked by a person, against the index's own list.\n"
        "3. **Confirm the APC on the journal's own statement.** The figure stored here came from a provider record "
        "unless `APC_verified` says otherwise, and it has not been paid.\n"
        "4. **Work the stored checklist** for the package. Every item starts unchecked; the platform cannot know "
        "what you have done and will not tick anything for you.\n"
        "5. **Resolve the gates as a named person** — JOURNAL_SELECTION, then SUBMIT_PAPER, then MAKE_PAYMENT if a "
        "fee is involved. An automated signature is rejected by the service.\n"
        "6. **Submit it yourself through the journal's portal**, then record the date and reference below so this "
        "workspace reflects reality. Recording is not transmitting.\n"
        "7. **Log correspondence and decisions** (desk rejection, reviews, revisions) under Peer review, and enter "
        "any fee in the cost ledger so the budget stays honest."
    )
    latest = submissions[0] if submissions else None
    if latest is None:
        st.caption("There is no package to run a checklist against yet.")
        return
    items = [c for c in (latest.checklist or []) if isinstance(c, dict)]
    if items:
        st.markdown(f"**Stored checklist for `{latest.code}` (verbatim from the row)**")
        for n, item in enumerate(items, start=1):
            st.markdown(f"{n}. {common.clip(item.get('text'), 300)}")
    else:
        st.caption(f"`{latest.code}` stored no checklist rows, so there is nothing to work through here. Re-prepare "
                   "the package after the venue record is completed.")
    st.caption(f"Packages live under `{latest.package_path or 'no path recorded'}` inside the configured export "
               f"directory `{get_settings().export_dir}`.")


def _record_form(session, project, submissions) -> None:
    from legalresearch.domain.enums import ApprovalGate
    from legalresearch.services import projects as project_svc

    st.markdown("### Record a submission you made by hand")
    if not submissions:
        st.caption("No package exists, so there is nothing to record against. Prepare one above first.")
        return
    st.caption("This writes the recorded state on the row: the date you submitted, the reference the journal gave "
               "you, and your name. It submits nothing. The service layer refuses a row that claims to be submitted "
               "without a human approval and a manually recorded date, so both are required here.")
    with st.form("pub_record"):
        sid = st.selectbox("Package", [s.id for s in submissions], key="pub_rec_sub",
                           format_func=lambda i: f"{next(s.code for s in submissions if s.id == i)} · "
                                                 f"{common.status_phrase(next(s.status for s in submissions if s.id == i))}")
        sub = next(s for s in submissions if s.id == sid)
        when = st.date_input("Date you actually submitted", value=None, key="pub_rec_date")
        reference = st.text_input("Reference / acknowledgement id from the journal", key="pub_rec_ref",
                                  placeholder="e.g. JRST-2026-0417")
        confirm = st.text_input(f"Type the package code ({sub.code}) to confirm", key="pub_rec_confirm")
        actor = common.human_actor("pub_record", "Your name (the person who submitted it)")
        submitted = st.form_submit_button("Record the manual submission")
    if not submitted:
        return
    if not actor:
        st.error("A submission is a human act. No name, nothing recorded.")
        return
    if str(confirm).strip() != sub.code:
        st.error(f"Confirmation mismatch: type {sub.code} exactly.")
        return
    if when is None:
        st.error("There is no date to record. Fill in when you submitted it, through the journal's own portal.")
        return
    gate = ApprovalGate.SUBMIT_PAPER
    if approvals.gate_status(session, project, gate) != "APPROVED":
        st.error(f"`{gate.value}` is not APPROVED for this project, so the row would read as submitted with no human "
                 "decision behind it — precisely the ambiguity the service refuses to store. Resolve that gate above, "
                 "as the same named person, first.")
        return
    try:
        sub.submitted_manually_on = when
        sub.submission_reference = reference.strip()[:128]
        sub.approved_by = actor[:64]
        sub.status = "SUBMITTED"
        session.flush()
        project_svc.audit(session, project.id, "ui.submission_recorded_manually", "publication_submission", sub.id,
                          after={"code": sub.code, "date": str(when), "reference": sub.submission_reference,
                                 "transmitted_by_this_platform": False},
                          note=f"recorded by {actor}; the act itself happened outside this platform",
                          actor=actor, actor_kind="USER")
        ok, cerr = common.commit(session)
    except Exception as exc:  # noqa: BLE001
        st.error(f"Nothing was written: {common.exception_text(exc)}")
        try:
            session.rollback()
        except Exception:  # noqa: BLE001
            pass
        return
    if not ok:
        st.error(f"Not persisted: {cerr}")
        return
    st.success(f"{sub.code} recorded as submitted by hand on {when}"
               + (f", reference {sub.submission_reference}" if sub.submission_reference else "") + ".")
    from legalresearch.journals import shortlist

    try:
        verdict = shortlist.assert_not_submitted(session, sub.id, action="verify")
        st.caption(f"Service now reports: {verdict.get('note') or verdict}")
    except PermissionError as exc:
        st.error(f"The service still objects to this row: {exc}")
    st.caption("That note is the service's wording: the platform records that a human submitted the paper, it never "
               "performs the submission.")


# --------------------------------------------------------------------------- readiness


def _readiness(session, project) -> None:
    st.markdown("### What is still missing")
    try:
        report = common.readiness(session, project)
    except Exception as exc:  # noqa: BLE001
        st.error(f"Readiness could not be computed: {common.exception_text(exc)}")
        return
    rows = [{"met": common.cell(c.met), "component": c.name, "weight": c.weight, "evidence": c.detail}
            for c in report.checks]
    common.show_table(rows, ["met", "component", "weight", "evidence"])
    st.progress(min(1.0, report.score / 100.0))
    unmet = [c.name for c in report.checks if not c.met]
    st.caption(
        f"Score {report.score}/100, computed in this view from the ledger, the approval records and the step "
        "summaries. It is a working-draft gauge: not a claim of publishability, not stored on the project row, and "
        "no reviewer agreed to anything with it."
    )
    if unmet:
        st.warning("Outstanding: " + "; ".join(unmet[:8]))
    else:
        st.info("Every recorded check has a satisfying row. That is still not a submission: readiness measures what "
                "is stored here, not what a journal thinks.")


__all__ = ["render_publication"]
