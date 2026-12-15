"""Area 9 of the brief: the database relationship graph.

`ResearchProject` is the root and every other table in the platform hangs off it. This
module walks each declared relationship in both directions, then pins what happens when a
row is removed — which children the ORM cascade takes with it, which pointers the DDL
nulls out, and which rows deliberately survive (the audit trail). It also proves
`init_schema()` is idempotent and additive: running it again must never drop a table or a
row.

Everything runs against a throwaway SQLite file under ``tmp_path`` with foreign keys
forced on by ``db.base._sqlite_pragmas``, so a cascade assertion here is the database's
real behaviour rather than an ORM convenience.
"""
from __future__ import annotations

import pytest
from sqlalchemy import func, inspect, select, text

from legalresearch.db import base as db_base
from legalresearch.db import models
from legalresearch.db.base import Base, init_schema, session_for_url, session_scope, set_engine_for_url
from legalresearch.domain.enums import (
    ApprovalGate, ApprovalState, CostClass, SourceKind, SourceType, TaskKind, TaskStatus,
)

URL_OF = {}  # fixture-populated: {id(session): sqlite url}, so a test can reopen the file


@pytest.fixture
def session(tmp_path):
    """A session on a private, fully-initialised SQLite file."""
    saved = (db_base._engine, db_base._SessionFactory)
    url = f"sqlite:///{(tmp_path / 'rels.db').as_posix()}"
    engine = set_engine_for_url(url)
    URL_OF["url"] = url
    init_schema(engine, with_fts=False)
    try:
        with session_scope() as db:
            yield db
    finally:
        db_base.dispose_engine()
        db_base._engine, db_base._SessionFactory = saved


def new_project(session, code="PRJ-REL", **kw):
    project = models.ResearchProject(
        code=code, title="Relationship graph playground", jurisdiction="India",
        status="ACTIVE", budget_max_inr=200.0, currency="INR", **kw,
    )
    session.add(project)
    session.flush()
    return project


def build_graph(session):
    """One of everything, connected the way the services connect them."""
    owner = models.User(username="dr-mehta", display_name="Dr Mehta", role="RESEARCHER")
    session.add(owner)
    project = new_project(session, owner=owner)

    question = models.ResearchQuestion(
        project_id=project.id, code="Q-01",
        question="Does the burden of proof shift in custodial death claims?",
    )
    authority_source = models.ResearchSource(
        project_id=project.id, code="SRC-0001", dedupe_key="doi:10.1/act",
        kind=SourceKind.PRIMARY_LEGAL_AUTHORITY, source_type=SourceType.STATUTE,
        title="The Evidence Act, 1872", doi="10.1/act",
    )
    scholarly_source = models.ResearchSource(
        project_id=project.id, code="SRC-0002", dedupe_key="doi:10.2/paper",
        kind=SourceKind.SCHOLARLY_PUBLICATION, source_type=SourceType.ACADEMIC_ARTICLE,
        title="Burden of proof in Indian custodial cases", doi="10.2/paper",
    )
    paper = models.AcademicPaper(
        source=scholarly_source, project_id=project.id, first_page="1", last_page="18",
    )
    session.add_all([question, authority_source, scholarly_source])
    session.flush()          # ids exist only once the parents are in the transaction
    session.add(paper)
    session.flush()
    citation = models.Citation(
        project_id=project.id, citing_paper_id=paper.id,
        cited_raw="R v. Hyams [1913] AC 388", cited_title="R v. Hyams",
    )
    resolved_edge = models.Citation(
        project_id=project.id, citing_paper_id=paper.id, cited_doi="10.1/act",
        cited_source_id=authority_source.id, cited_raw="Evidence Act 1872", resolved=True,
    )
    theme = models.LiteratureTheme(
        project_id=project.id, code="TH-01", name="Burden of proof", keywords=["proof"],
    )
    authority = models.LegalAuthority(
        project_id=project.id, source_id=authority_source.id, code="AUTH-01",
        full_citation="The Evidence Act, 1872 (Act No. 1 of 1872)", act_no="1 of 1872",
    )
    session.add_all([theme, authority])
    session.flush()
    child_theme = models.LiteratureTheme(
        project_id=project.id, code="TH-02", name="Custodial death", parent_id=theme.id,
    )
    provision = models.StatutoryProvision(
        authority_id=authority.id, provision_ref="s. 114-A", heading="Presumption of cruelty",
        text="Where a woman dies within seven days... burden shifts.",
    )
    case = models.Case(
        authority_id=authority.id, project_id=project.id, case_name="D.K. Basu v. State of W.B.",
    )
    comparative = models.ComparativeAnalysis(
        project_id=project.id, code="CMP-01", jurisdiction="United Kingdom",
        authority_id=authority.id, selection_rationale="Same common-law root.",
    )

    claim = models.ExtractedClaim(
        project_id=project.id, code="CLM-0001",
        claim_text="The burden shifts to the authorities once custodial injury is shown.",
        question_code=question.code,
    )
    other_claim = models.ExtractedClaim(
        project_id=project.id, code="CLM-0002", claim_text="Nothing here is invented.",
    )
    session.add_all([claim, other_claim])
    session.flush()
    evidence = models.ClaimEvidence(
        claim_id=claim.id, source_id=authority_source.id, relation="SUPPORTS",
        pinpoint="s. 114-A", quote_text="burden shifts",
    )
    gap = models.ResearchGap(project_id=project.id, code="GAP-01", title="No Indian empirical study")
    originality = models.OriginalityReport(project_id=project.id, code="ORG-01")

    document = models.Document(
        project_id=project.id, source_id=authority_source.id,
        original_filename="act.pdf", stored_path="/tmp/act.pdf", sha256="a" * 64,
    )
    session.add(document)
    session.flush()
    chunk_a = models.DocumentChunk(document_id=document.id, ordinal=0, text="first", locator="p. 1")
    chunk_b = models.DocumentChunk(document_id=document.id, ordinal=1, text="second", locator="p. 2")

    manuscript = models.ManuscriptVersion(project_id=project.id, version=1, title="Draft one")
    session.add(manuscript)
    session.flush()
    section_two = models.ManuscriptSection(
        manuscript_id=manuscript.id, ordinal=1, heading="Doctrine",
        content_markdown="Text [[CLM-0001]]", claim_codes=["CLM-0001"],
    )
    section_one = models.ManuscriptSection(
        manuscript_id=manuscript.id, ordinal=0, heading="Introduction",
        content_markdown="Intro prose.",
    )
    session.add_all([chunk_a, chunk_b, section_one, section_two])
    session.flush()
    review = models.ResearchReview(project_id=project.id, code="REV-01", manuscript_id=manuscript.id)

    task = models.ResearchTask(
        project_id=project.id, code="T-01", name="Draft manuscript",
        kind=TaskKind.HUMAN_APPROVAL, status=TaskStatus.WAITING_APPROVAL,
    )
    session.add(task)
    session.flush()
    approval = models.ApprovalRecord(
        project_id=project.id, gate=ApprovalGate.FINAL_MANUSCRIPT, state=ApprovalState.PENDING,
        subject_type="task", subject_id=task.code, title="Approve the draft",
        task_id=task.id, decided_by_user_id=owner.id,
    )
    session.flush()
    task.approval_id = approval.id

    decision = models.ProjectDecision(
        project_id=project.id, decision="Narrow the comparator set to two jurisdictions.",
    )
    usage = models.ApiUsage(project_id=project.id, provider="crossref", cost_class=CostClass.FREE)
    session.add(usage)
    session.flush()          # the cost row below points at it
    cost = models.CostEntry(
        project_id=project.id, entry_code="COST-01", item="crossref search",
        direction="SPEND", amount_inr=3.5, cost_class=CostClass.FREE, api_usage_id=usage.id,
    )
    llm = models.LlmCall(project_id=project.id, agent_name="drafting_agent", backend="none")
    run = models.WorkflowRun(project_id=project.id, name="pipeline")
    checkpoint = models.CheckpointRecord(
        project_id=project.id, scope="extract", key="SRC-0002", payload={"page": 3},
    )
    audit = models.AuditLog(
        project_id=project.id, actor="dr-mehta", actor_kind="USER", action="project.created",
    )
    journal = models.Journal(project_id=project.id, code="JR-01", title="JILI")
    session.add(journal)
    session.flush()          # the submission below points at it
    submission = models.PublicationSubmission(
        project_id=project.id, journal_id=journal.id, manuscript_id=manuscript.id, code="SUB-01",
    )
    sample = models.WritingSample(
        project_id=project.id, label="LLM essay", text="A paragraph I wrote.",
        source_document_id=document.id,
    )
    graph = {
        "owner": owner, "project": project, "question": question,
        "authority_source": authority_source, "scholarly_source": scholarly_source,
        "paper": paper, "citation": citation, "resolved_edge": resolved_edge,
        "theme": theme, "child_theme": child_theme, "authority": authority,
        "provision": provision, "case": case, "comparative": comparative,
        "claim": claim, "other_claim": other_claim, "evidence": evidence, "gap": gap,
        "originality": originality, "document": document, "chunk_a": chunk_a,
        "chunk_b": chunk_b, "manuscript": manuscript, "s_intro": section_one,
        "s_doctrine": section_two, "review": review, "task": task, "approval": approval,
        "decision": decision, "usage": usage, "cost": cost, "llm": llm, "run": run,
        "checkpoint": checkpoint, "audit": audit, "journal": journal,
        "submission": submission, "sample": sample,
    }
    for obj in graph.values():
        session.add(obj)
    session.flush()
    theme.papers.append(paper)
    task.approval_id = approval.id
    session.flush()
    return graph


def test_no_declared_relationship__nulls_a_required_foreign_key():
    """Guards the defect class behind `ResearchSource.evidences`, which broke source deletion.

    When a parent row has a relationship to a child whose foreign key is NOT NULL, the ORM
    deletes the parent by setting that column to NULL — unless the relationship cascades or
    defers to the database (`passive_deletes`). SQLite would have done the right thing from the
    DDL, so the mistake is invisible until someone deletes a row and gets `IntegrityError`.
    A required link is either removed with its parent or left to the schema; it is never nulled.
    """
    from sqlalchemy.orm import configure_mappers

    configure_mappers()
    by_table = {m.local_table.name: m for m in Base.registry.mappers}
    unsafe = []
    for dependent in Base.registry.mappers:          # the table holding the foreign key
        for column in dependent.local_table.columns:
            for fk in column.foreign_keys:
                if column.nullable:
                    continue                          # SET NULL is a legitimate answer
                referenced = by_table.get(fk.column.table.name)
                if referenced is None:
                    continue
                for prop in referenced.relationships:
                    if prop.mapper is not dependent:
                        continue
                    cascade = prop._cascade
                    if not (cascade.delete_orphan or cascade.delete or prop.passive_deletes):
                        unsafe.append(f"{dependent.local_table.name}.{column.name} "
                                      f"via {referenced.class_.__name__}.{prop.key}")
    assert unsafe == [], "ORM would null a NOT NULL column on delete: " + ", ".join(sorted(unsafe))


def db_row(session, model, row_id):
    """The row as the **database** holds it, not as this session last saw it.

    Sessions here run with `expire_on_commit=False` (src/legalresearch/db/base.py), which is what lets a
    service keep using an object after its commit. The cost is that an `ON DELETE SET NULL` applied
    by SQLite is invisible to an object that was already loaded, so a cascade test that reads the
    stale attribute is testing the cache. Expiring first makes the next `get` a real SELECT.
    """
    session.expire_all()
    return session.get(model, row_id)


def count(session, model):
    return session.scalar(select(func.count()).select_from(model)) or 0


# --------------------------------------------------------------- schema bootstrap

def test_init_schema_reports_a_predictable_shape(session):
    engine = session.get_bind()
    info = init_schema(engine, with_fts=True)
    assert set(info) >= {"tables_created", "table_count", "fts_enabled", "dialect"}
    assert info["dialect"] == "sqlite"
    assert isinstance(info["tables_created"], list)
    assert isinstance(info["table_count"], int)
    assert isinstance(info["fts_enabled"], bool)
    assert info["table_count"] > 20


def test_init_schema_is_idempotent_on_an_existing_database(session):
    engine = session.get_bind()
    session.commit()
    first = init_schema(engine, with_fts=False)
    second = init_schema(engine, with_fts=False)
    assert second["tables_created"] == []          # nothing new was built
    assert second["table_count"] == first["table_count"]
    third = init_schema(engine)                     # default path, FTS on
    assert third["table_count"] >= first["table_count"]
    assert third["tables_created"] == [] or set(third["tables_created"]) <= {
        t for t in inspect(engine).get_table_names()
    }


def test_init_schema_never_drops_existing_rows(session):
    project = new_project(session, code="PRJ-KEPT")
    session.add(models.ResearchQuestion(
        project_id=project.id, code="Q-01", question="Survive a re-run?"
    ))
    session.commit()
    engine = session.get_bind()
    info = init_schema(engine, with_fts=False)
    assert info["tables_created"] == []
    init_schema(engine, with_fts=True)
    assert count(session, models.ResearchProject) == 1
    assert count(session, models.ResearchQuestion) == 1
    again = session.get(models.ResearchProject, project.id)
    assert again.title == "Relationship graph playground"
    assert again.questions[0].question == "Survive a re-run?"


def test_every_mapped_table_exists_in_the_database(session):
    session.commit()
    actual = set(inspect(session.get_bind()).get_table_names())
    mapped = set(Base.metadata.tables)
    assert mapped, "models were not imported"
    assert mapped <= actual, f"missing: {sorted(mapped - actual)}"


def test_fts_mirrors_are_additive_and_leave_rows_intact(session):
    project = new_project(session)
    session.add(models.ResearchQuestion(
        project_id=project.id, code="Q-09", question="Indexed?"
    ))
    session.commit()                     # release the write lock before DDL
    engine = session.get_bind()
    before = set(inspect(engine).get_table_names())
    info = init_schema(engine, with_fts=True)
    if not info["fts_enabled"]:
        pytest.skip("this SQLite build has no FTS5")
    assert set(inspect(engine).get_table_names()) - before
    assert count(session, models.ResearchQuestion) == 1


def test_foreign_key_enforcement_is_actually_on(session):
    with pytest.raises(Exception) as excinfo:
        session.add(models.ResearchQuestion(project_id=999999, code="Q-X", question="orphan"))
        session.flush()
    assert "FOREIGN KEY" in str(excinfo.value).upper()
    session.rollback()


# ------------------------------------------------------------- walking the graph

def test_project_collections_hold_every_child(session):
    g = build_graph(session)
    p = g["project"]
    assert g["question"] in p.questions
    assert g["task"] in p.tasks
    assert set(p.sources) == {g["authority_source"], g["scholarly_source"]}
    assert set(p.claims) == {g["claim"], g["other_claim"]}
    assert g["gap"] in p.gaps
    assert g["cost"] in p.cost_entries
    assert g["approval"] in p.approvals
    assert g["decision"] in p.decisions


def test_child_rows_point_back_at_their_project(session):
    g = build_graph(session)
    p = g["project"]
    for row in (
        g["question"], g["task"], g["claim"], g["gap"], g["approval"], g["decision"],
        g["authority"], g["case"], g["comparative"], g["manuscript"], g["journal"],
        g["submission"], g["sample"], g["document"], g["usage"], g["cost"], g["llm"],
        g["run"], g["checkpoint"], g["audit"], g["originality"], g["citation"],
        g["theme"], g["paper"], g["scholarly_source"], g["authority_source"],
    ):
        assert getattr(row, "project_id", p.id) == p.id


def test_source_hub_reaches_paper_and_authority(session):
    g = build_graph(session)
    assert g["scholarly_source"].paper is g["paper"]
    assert g["paper"].source is g["scholarly_source"]
    assert g["authority_source"].legal_authority is g["authority"]
    assert g["authority"].source is g["authority_source"]
    assert g["scholarly_source"].legal_authority is None
    assert g["authority_source"].paper is None


def test_claim_evidence_link_is_navigable_from_both_ends(session):
    g = build_graph(session)
    assert list(g["claim"].evidences) == [g["evidence"]]
    assert g["evidence"].claim is g["claim"]
    assert g["evidence"].source is g["authority_source"]
    assert g["authority_source"].evidences == [g["evidence"]]
    assert g["claim"].has_support is True
    assert g["other_claim"].evidences == []


def test_authority_children_and_case_are_reachable(session):
    g = build_graph(session)
    assert list(g["authority"].provisions) == [g["provision"]]
    assert g["provision"].authority is g["authority"]
    assert g["authority"].case is g["case"]
    assert g["case"].authority is g["authority"]
    assert g["comparative"].authority is g["authority"]


def test_manuscript_sections_come_back_in_ordinal_order(session):
    g = build_graph(session)
    assert [s.ordinal for s in g["manuscript"].sections] == [0, 1]
    assert [s.heading for s in g["manuscript"].sections] == ["Introduction", "Doctrine"]
    assert g["s_doctrine"].manuscript is g["manuscript"]


def test_document_chunks_are_ordered_children_of_the_document(session):
    g = build_graph(session)
    assert [c.ordinal for c in g["document"].chunks] == [0, 1]
    assert g["chunk_a"].document is g["document"]
    assert g["document"].source is g["authority_source"]
    assert g["authority_source"].documents == [g["document"]]


def test_paper_and_theme_link_both_ways(session):
    g = build_graph(session)
    assert list(g["theme"].papers) == [g["paper"]]
    assert list(g["paper"].themes) == [g["theme"]]
    assert g["child_theme"].parent_id == g["theme"].id


def test_citation_edges_walk_from_the_citing_paper(session):
    g = build_graph(session)
    assert set(g["paper"].citing_edges) == {g["citation"], g["resolved_edge"]}
    assert g["citation"].cited_source is None            # unresolved reference stays null
    assert g["citation"].resolved is False
    assert g["resolved_edge"].cited_source is g["authority_source"]


def test_task_and_approval_reference_each_other(session):
    g = build_graph(session)
    assert g["task"].approval_id == g["approval"].id
    assert g["approval"].task_id == g["task"].id
    assert g["approval"].decided_by_user_id == g["owner"].id
    assert g["owner"].projects == [g["project"]]
    assert g["project"].owner is g["owner"]


def test_budget_properties_sum_the_ledger_children(session):
    g = build_graph(session)
    session.add(models.CostEntry(
        project_id=g["project"].id, entry_code="COST-02", direction="REFUND", amount_inr=1.0,
    ))
    session.add(models.CostEntry(
        project_id=g["project"].id, entry_code="COST-03", direction="SPEND", amount_inr=6.5,
    ))
    session.flush()
    assert g["project"].budget_spent_inr == 10.0
    assert g["project"].budget_remaining_inr == 190.0


def test_cost_row_links_to_the_usage_row_and_the_task(session):
    g = build_graph(session)
    assert g["cost"].api_usage_id == g["usage"].id
    assert g["cost"].task_id is None
    session.add(models.CostEntry(
        project_id=g["project"].id, entry_code="COST-04", direction="SPEND", amount_inr=1.0,
        task_id=g["task"].id, approval_id=g["approval"].id,
        supersedes_entry_id=g["cost"].id,
    ))
    session.flush()
    assert count(session, models.CostEntry) == 2      # COST-01 from the graph, plus this one
    assert g["cost"].supersedes_entry_id is None      # the superseding row points at the old one
    new = session.scalar(select(models.CostEntry).where(
        models.CostEntry.entry_code == "COST-04"))
    assert (new.task_id, new.approval_id, new.supersedes_entry_id) == (
        g["task"].id, g["approval"].id, g["cost"].id)


def test_submission_and_review_attach_to_their_targets(session):
    g = build_graph(session)
    assert g["submission"].journal is g["journal"]
    assert g["journal"].submissions == [g["submission"]]
    assert g["submission"].manuscript is g["manuscript"]
    assert g["review"].manuscript is g["manuscript"]
    assert g["sample"].source_document_id == g["document"].id


# ---------------------------------------------------------------- cascades / orphans

def test_deleting_a_project_removes_every_child_row(session):
    g = build_graph(session)
    pid = g["project"].id
    session.flush()
    session.commit()
    session.delete(g["project"])
    session.commit()
    survivors = {
        name: session.scalar(
            select(func.count()).select_from(model).where(model.project_id == pid)
        ) or 0
        for name, model in (
            ("questions", models.ResearchQuestion), ("sources", models.ResearchSource),
            ("papers", models.AcademicPaper), ("citations", models.Citation),
            ("themes", models.LiteratureTheme), ("authorities", models.LegalAuthority),
            ("cases", models.Case),
            ("comparative", models.ComparativeAnalysis), ("claims", models.ExtractedClaim),
            ("gaps", models.ResearchGap),
            ("originality", models.OriginalityReport), ("documents", models.Document),
            ("manuscripts", models.ManuscriptVersion), ("reviews", models.ResearchReview),
            ("journals", models.Journal), ("submissions", models.PublicationSubmission),
            ("samples", models.WritingSample), ("tasks", models.ResearchTask),
            ("approvals", models.ApprovalRecord), ("decisions", models.ProjectDecision),
            ("usage", models.ApiUsage), ("costs", models.CostEntry),
            ("llm", models.LlmCall), ("runs", models.WorkflowRun),
            ("checkpoints", models.CheckpointRecord),
        )
    }
    # Four tables carry no project_id of their own; they reach the project through their parent, so
    # they are counted with a join. A leak here would be an orphan row pointing at a deleted project.
    joined = {
        ("provisions", models.StatutoryProvision, models.LegalAuthority,
         models.StatutoryProvision.authority_id): session.scalar(
            select(func.count()).select_from(models.StatutoryProvision).join(
                models.LegalAuthority, models.LegalAuthority.id == models.StatutoryProvision.authority_id)
        ) or 0,
        ("evidence", models.ClaimEvidence, models.ExtractedClaim,
         models.ClaimEvidence.claim_id): session.scalar(
            select(func.count()).select_from(models.ClaimEvidence)) or 0,
        ("chunks", models.DocumentChunk, models.Document,
         models.DocumentChunk.document_id): session.scalar(
            select(func.count()).select_from(models.DocumentChunk)) or 0,
        ("sections", models.ManuscriptSection, models.ManuscriptVersion,
         models.ManuscriptSection.manuscript_id): session.scalar(
            select(func.count()).select_from(models.ManuscriptSection)) or 0,
    }
    assert {name: n for name, n in ((k[0], v) for k, v in joined.items()) if n} == {}
    assert {k: v for k, v in survivors.items() if v} == {}
    assert count(session, models.ResearchProject) == 0


def test_audit_trail_survives_the_project_it_describes(session):
    """`audit_logs.project_id` is a plain column, not an FK: the trail is append-only."""
    g = build_graph(session)
    pid = g["project"].id
    audit_id = g["audit"].id
    session.commit()
    session.delete(g["project"])
    session.commit()
    assert session.scalar(select(models.AuditLog).where(models.AuditLog.id == audit_id)) is not None
    assert session.scalar(
        select(func.count()).select_from(models.AuditLog).where(models.AuditLog.project_id == pid)
    ) == 1


def test_deleting_a_claim_removes_only_its_own_evidence_links(session):
    g = build_graph(session)
    source_id = g["authority_source"].id
    session.add(models.ClaimEvidence(claim_id=g["other_claim"].id, source_id=source_id,
                                     relation="CONTRADICTS", pinpoint="s. 114-A"))
    session.commit()
    session.delete(g["claim"])
    session.commit()
    assert count(session, models.ClaimEvidence) == 1          # the other claim's link stays
    assert session.get(models.ResearchSource, source_id) is not None
    assert g["other_claim"].project_id is not None


def test_deleting_a_source_takes_its_paper_and_authority_but_not_documents(session):
    g = build_graph(session)
    doc_id, chunk_ids = g["document"].id, [c.id for c in (g["chunk_a"], g["chunk_b"])]
    authority_id, claim_id = g["authority"].id, g["claim"].id
    session.commit()
    session.delete(g["authority_source"])
    session.commit()
    # The ledger link needs its source to mean anything, so it goes with the row; the claim it
    # supported is a separate record and survives.
    assert count(session, models.ClaimEvidence) == 0
    assert db_row(session, models.ExtractedClaim, claim_id) is not None
    assert session.get(models.LegalAuthority, authority_id) is None
    assert session.get(models.StatutoryProvision, g["provision"].id) is None
    assert session.get(models.Case, g["case"].id) is None
    # the document survives; its source pointer is nulled by the DDL
    doc = db_row(session, models.Document, doc_id)
    assert doc is not None and doc.source_id is None
    assert all(session.get(models.DocumentChunk, cid) is not None for cid in chunk_ids)
    # ... and the citation that resolved to it is still there, now unresolved
    edge = session.get(models.Citation, g["resolved_edge"].id)
    assert edge is not None and edge.cited_source_id is None
    # the comparative study survives with its authority pointer cleared
    comparative = session.get(models.ComparativeAnalysis, g["comparative"].id)
    assert comparative is not None and comparative.authority_id is None


def test_deleting_a_document_removes_its_chunks(session):
    g = build_graph(session)
    ids = [g["chunk_a"].id, g["chunk_b"].id]
    session.commit()
    session.delete(g["document"])
    session.commit()
    assert count(session, models.DocumentChunk) == 0
    assert [session.get(models.DocumentChunk, i) for i in ids] == [None, None]


def test_deleting_a_paper_removes_its_citation_edges(session):
    g = build_graph(session)
    edge_id = g["citation"].id
    session.commit()
    session.delete(g["paper"])
    session.commit()
    assert session.get(models.Citation, edge_id) is None
    assert count(session, models.ResearchSource) == 2      # the source itself is untouched


def test_deleting_a_manuscript_nulls_inbound_pointers_and_keeps_sections_gone(session):
    g = build_graph(session)
    section_id, submission_id, review_id = g["s_intro"].id, g["submission"].id, g["review"].id
    session.commit()
    session.delete(g["manuscript"])
    session.commit()
    assert db_row(session, models.ManuscriptSection, section_id) is None
    assert db_row(session, models.PublicationSubmission, submission_id).manuscript_id is None
    assert db_row(session, models.ResearchReview, review_id).manuscript_id is None


def test_deleting_a_section_leaves_the_manuscript_and_its_siblings(session):
    g = build_graph(session)
    session.commit()
    session.delete(g["s_doctrine"])
    session.commit()
    assert count(session, models.ManuscriptSection) == 1
    manuscript_id = g["manuscript"].id
    session.commit()
    assert [sc.heading for sc in db_row(session, models.ManuscriptVersion, manuscript_id).sections] == ["Introduction"]


def test_deleting_a_task_leaves_the_approval_but_clears_its_task_pointer(session):
    g = build_graph(session)
    approval_id = g["approval"].id
    session.commit()
    session.delete(g["task"])
    session.commit()
    approval = db_row(session, models.ApprovalRecord, approval_id)
    assert approval is not None and approval.task_id is None
    assert session.get(models.ResearchTask, g["task"].id) is None
    assert g["project"].approvals == [approval]


def test_deleting_an_approval_clears_pointers_without_touching_the_cost_ledger(session):
    g = build_graph(session)
    cost_id, task_id, usage_id = g["cost"].id, g["task"].id, g["usage"].id
    session.commit()
    session.delete(g["approval"])
    session.commit()
    assert db_row(session, models.CostEntry, cost_id).approval_id is None
    assert db_row(session, models.ResearchTask, task_id).approval_id is None
    assert db_row(session, models.ApiUsage, usage_id).approval_id is None


def test_deleting_a_theme_removes_the_link_rows_but_not_the_paper(session):
    g = build_graph(session)
    paper_id = g["paper"].id
    session.commit()
    session.delete(g["theme"])
    session.commit()
    assert session.get(models.AcademicPaper, paper_id) is not None
    with session.get_bind().connect() as conn:
        left = conn.execute(
            text("SELECT COUNT(*) FROM paper_theme_links WHERE paper_id = :p"), {"p": paper_id}
        ).scalar()
    assert left == 0
    assert db_row(session, models.AcademicPaper, paper_id).themes == []


def test_deleting_a_journal_removes_its_prepared_submissions(session):
    """The ORM cascade on `Journal.submissions` outranks the SET NULL in the DDL."""
    g = build_graph(session)
    submission_id = g["submission"].id
    session.commit()
    session.delete(g["journal"])
    session.commit()
    assert db_row(session, models.PublicationSubmission, submission_id) is None


def test_deleting_the_owner_leaves_the_research_behind(session):
    """An account is a name, not a container: deleting it un-owns the project, it does not erase it.

    `owner_id` carries ON DELETE SET NULL and `User.projects` is declared `passive_deletes=True`, so
    SQLite does the re-parenting. Were the relationship delete-orphan instead, the same delete would
    take every source, claim and ledger row under it — which is why this is pinned here.
    """
    g = build_graph(session)
    pid, owner_id = g["project"].id, g["owner"].id
    session.commit()
    session.delete(g["owner"])
    session.commit()
    project = db_row(session, models.ResearchProject, pid)
    assert project is not None and project.owner_id is None
    assert count(session, models.User) == 0
    assert count(session, models.ResearchQuestion) == 1
    assert count(session, models.ResearchSource) == 2
    with session.get_bind().connect() as conn:
        assert conn.execute(
            text("SELECT owner_id FROM research_projects WHERE id = :p"), {"p": pid}
        ).scalar() is None
    assert owner_id not in {r[0] for r in session.execute(select(models.User.id)).all()}


def test_unowned_projects_are_left_alone_when_a_user_goes(session):
    project = new_project(session, code="PRJ-NOOWNER")
    session.add(models.ResearchQuestion(project_id=project.id, code="Q-01", question="Orphan safe?"))
    other = models.User(username="temp", display_name="Temp")
    session.add(other)
    session.flush()
    owned = new_project(session, code="PRJ-OWNED", owner=other)
    session.commit()
    session.delete(other)
    session.commit()
    assert db_row(session, models.ResearchProject, project.id) is not None
    assert db_row(session, models.ResearchProject, owned.id).owner_id is None
    assert count(session, models.ResearchQuestion) == 1


def test_an_unowned_project_outlives_the_user_who_once_ran_it(session):
    """Re-pointing `owner_id` at NULL is the soft path; deleting the account is the hard one."""
    owner = models.User(username="leaver", display_name="Leaver")
    session.add(owner)
    project = new_project(session, code="PRJ-LEAVING", owner=owner)
    session.flush()
    project.owner = None
    session.flush()
    assert project.owner_id is None
    session.commit()
    session.delete(owner)
    session.commit()
    assert session.get(models.ResearchProject, project.id) is not None


# ---------------------------------------------------------------- integrity rules

def test_codes_are_unique_per_project_not_globally(session):
    a = new_project(session, code="PRJ-A")
    b = new_project(session, code="PRJ-B")
    for pid in (a.id, b.id):
        session.add(models.ExtractedClaim(project_id=pid, code="CLM-0001", claim_text="Same code"))
    session.flush()
    with pytest.raises(Exception) as excinfo:
        session.add(models.ExtractedClaim(project_id=a.id, code="CLM-0001", claim_text="Twice"))
        session.flush()
    assert "UNIQUE" in str(excinfo.value).upper()
    session.rollback()


def test_source_dedupe_key_is_project_scoped(session):
    a = new_project(session, code="PRJ-A")
    b = new_project(session, code="PRJ-B")
    for pid, code in ((a.id, "SRC-0001"), (b.id, "SRC-0001")):
        session.add(models.ResearchSource(
            project_id=pid, code=code, dedupe_key="doi:10.9/shared",
            kind=SourceKind.SCHOLARLY_PUBLICATION, title="Shared record",
        ))
    session.flush()
    with pytest.raises(Exception) as excinfo:
        session.add(models.ResearchSource(
            project_id=a.id, code="SRC-0002", dedupe_key="doi:10.9/shared",
            kind=SourceKind.SCHOLARLY_PUBLICATION, title="Twin row",
        ))
        session.flush()
    assert "UNIQUE" in str(excinfo.value).upper()
    session.rollback()


def test_one_paper_and_one_authority_per_source(session):
    g = build_graph(session)
    session.commit()
    with pytest.raises(Exception) as excinfo:
        session.add(models.AcademicPaper(source_id=g["scholarly_source"].id,
                                        project_id=g["project"].id))
        session.flush()
    assert "UNIQUE" in str(excinfo.value).upper()
    session.rollback()
    # The graph already hangs one authority off `authority_source`; the constraint says a *second*
    # authority cannot share any source, so the probe uses the other source in the graph.
    session.add(models.LegalAuthority(project_id=g["project"].id,
                                     source_id=g["scholarly_source"].id, code="AUTH-02"))
    session.flush()
    assert count(session, models.LegalAuthority) == 2
    session.rollback()
    with pytest.raises(Exception) as excinfo2:
        session.add(models.LegalAuthority(project_id=g["project"].id,
                                         source_id=g["authority_source"].id, code="AUTH-03"))
        session.flush()
    assert "UNIQUE" in str(excinfo2.value).upper()
    session.rollback()


def test_child_ordinals_are_unique_within_their_parent(session):
    g = build_graph(session)
    session.commit()
    with pytest.raises(Exception) as excinfo:
        session.add(models.DocumentChunk(document_id=g["document"].id, ordinal=1, text="dupe"))
        session.flush()
    assert "UNIQUE" in str(excinfo.value).upper()
    session.rollback()
    manuscript_id = g["manuscript"].id
    with pytest.raises(Exception) as excinfo2:
        session.add(models.ManuscriptSection(manuscript_id=manuscript_id, ordinal=0,
                                            heading="Dupe"))
        session.flush()
    assert "UNIQUE" in str(excinfo2.value).upper()
    session.rollback()
    # the same ordinal under a different parent is fine
    other = models.ManuscriptVersion(project_id=g["project"].id, version=2)
    session.add(other)
    session.flush()
    session.add(models.ManuscriptSection(manuscript_id=other.id, ordinal=0, heading="Fine"))
    session.flush()
    assert count(session, models.ManuscriptSection) == 3


def test_evidence_link_identity_is_per_pinpoint(session):
    g = build_graph(session)
    session.commit()
    with pytest.raises(Exception) as excinfo:
        session.add(models.ClaimEvidence(
            claim_id=g["claim"].id, source_id=g["authority_source"].id,
            relation="SUPPORTS", pinpoint="s. 114-A",
        ))
        session.flush()
    assert "UNIQUE" in str(excinfo.value).upper()
    session.rollback()
    session.add(models.ClaimEvidence(
        claim_id=g["claim"].id, source_id=g["authority_source"].id,
        relation="SUPPORTS", pinpoint="s. 114-B",
    ))
    session.flush()
    assert count(session, models.ClaimEvidence) == 2


def test_provision_reference_is_unique_within_an_authority(session):
    g = build_graph(session)
    session.flush()
    with pytest.raises(Exception) as excinfo:
        session.add(models.StatutoryProvision(
            authority_id=g["authority"].id, provision_ref="s. 114-A", text="again"))
        session.flush()
    assert "UNIQUE" in str(excinfo.value).upper()
    session.rollback()


def test_cost_entry_codes_and_checkpoint_versions_are_scoped(session):
    g = build_graph(session)
    session.commit()
    with pytest.raises(Exception):
        session.add(models.CostEntry(project_id=g["project"].id, entry_code="COST-01"))
        session.flush()
    session.rollback()
    with pytest.raises(Exception):
        session.add(models.CheckpointRecord(
            project_id=g["project"].id, scope="extract", key="SRC-0002", version=1))
        session.flush()
    session.rollback()
    # a second version is the normal way forward
    session.add(models.CheckpointRecord(
        project_id=g["project"].id, scope="extract", key="SRC-0002", version=2,
        payload={"page": 9}, is_current=False))
    session.flush()
    assert count(session, models.CheckpointRecord) == 2


def test_citation_edge_dedup_key(session):
    g = build_graph(session)
    session.flush()
    with pytest.raises(Exception) as excinfo:
        session.add(models.Citation(
            project_id=g["project"].id, citing_paper_id=g["paper"].id,
            cited_doi="", cited_raw="R v. Hyams [1913] AC 388",
        ))
        session.flush()
    assert "UNIQUE" in str(excinfo.value).upper()
    session.rollback()


# ---------------------------------------------------------------- reopen safety

def test_the_whole_graph_is_readable_from_a_fresh_session(session):
    g = build_graph(session)
    pid = g["project"].id
    claim_id = g["claim"].id
    session.commit()
    url = URL_OF["url"]
    other = session_for_url(url)
    try:
        project = other.get(models.ResearchProject, pid)
        assert project.code == "PRJ-REL"
        assert len(project.sources) == 2
        assert len(project.claims) == 2
        assert len(project.tasks) == 1
        assert len(project.approvals) == 1
        assert len(project.cost_entries) == 1
        assert len(project.questions) == 1
        assert len(project.gaps) == 1
        claim = other.get(models.ExtractedClaim, claim_id)
        assert claim.evidences[0].source.legal_authority.full_citation.startswith("The Evidence Act")
        assert claim.evidences[0].source.documents[0].chunks[1].locator == "p. 2"
        assert other.scalar(select(func.count()).select_from(models.LegalAuthority)) == 1
        assert other.scalar(select(func.count()).select_from(models.Case)) == 1
        assert other.scalar(
            select(func.count()).select_from(models.ManuscriptSection)
        ) == 2
        assert project.budget_spent_inr == 3.5
    finally:
        other.get_bind().dispose()
        other.close()


def test_relationship_objects_are_the_same_rows_across_sessions(session):
    g = build_graph(session)
    session.commit()
    url = URL_OF["url"]
    other = session_for_url(url)
    try:
        mine = other.scalars(select(models.ResearchSource).where(
            models.ResearchSource.project_id == g["project"].id)).all()
        theirs = {s.id: s for s in mine}
        assert theirs[g["authority_source"].id].code == "SRC-0001"
        assert theirs[g["scholarly_source"].id].paper.first_page == "1"
    finally:
        other.get_bind().dispose()
        other.close()
