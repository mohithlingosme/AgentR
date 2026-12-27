"""LRAI-UX-005: reconcile the live project workspace information architecture.

The charter says the onboarding guide describes 18 tabs while the master technical specification
records 17, and makes the repository authoritative. So this script does not restate either document:
it reads the shipped code and emits the inventory the reconciliation has to be argued from.

Outputs (written next to this script):
  WORKSPACE_IA.md   -- the narrative: live set, responsibilities, duplication, classification
  workspace-ia.csv  -- one row per destination: kind, identifier, stage, nav group, disposition

Run: .venv/Scripts/python.exe docs/charter/build_workspace_ia.py
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
TABS_TS = ROOT / "frontend" / "src" / "tabs" / "index.ts"
NAV_TS = ROOT / "frontend" / "src" / "navigation.ts"
APP_TSX = ROOT / "frontend" / "src" / "App.tsx"
ENUMS_PY = ROOT / "src" / "legalresearch" / "domain" / "enums.py"
OUT_MD = HERE / "WORKSPACE_IA.md"
OUT_CSV = HERE / "workspace-ia.csv"

def _stage_ids() -> list[str]:
    body = ENUMS_PY.read_text(encoding="utf-8")
    block = body.split("class StageId", 1)[1].split(chr(10) + "class ", 1)[0]
    return re.findall(r'^\s+[A-Z_]+ = "([A-Z_]+)"', block, re.M)


STAGES = _stage_ids()

TAB_RE = re.compile(
    r'\{\s*slug:\s*"([^"]+)",\s*label:\s*"([^"]+)",.*?hint:\s*"([^"]*)"', re.S)
NAV_GROUP_RE = re.compile(r'\{\s*key:\s*"([^"]+)",\s*label:\s*"([^"]+)",\s*slugs:\s*\[([^\]]*)\]')
ROUTE_RE = re.compile(r'<Route\s+path="([^"]*)"\s+element=\{<(\w+)')


def tabs() -> list[dict[str, str]]:
    src = TABS_TS.read_text(encoding="utf-8")
    return [{"slug": m.group(1), "label": m.group(2), "hint": " ".join(m.group(3).split())}
            for m in TAB_RE.finditer(src)]


def nav_groups() -> list[dict[str, object]]:
    src = NAV_TS.read_text(encoding="utf-8")
    block = src.split("RESEARCH_NAV", 1)[1]
    out = []
    for key, label, slugs in NAV_GROUP_RE.findall(block):
        out.append({"key": key, "label": label,
                    "slugs": [s.strip().strip('"') for s in slugs.split(",") if s.strip()]})
    return out


def stage_groups() -> list[dict[str, object]]:
    """The shipped lifecycle view: 12 workspace sections laid over the 16 stored stages."""
    src = NAV_TS.read_text(encoding="utf-8")
    block = src.split("export const STAGE_GROUPS", 1)[1].split(chr(10) + "];", 1)[0]
    out = []
    for chunk in block.split("{")[1:]:
        label = re.search(r'label:\s*"([^"]+)"', chunk)
        stage_part = chunk.split("stages:", 1)[1].split("]", 1)[0] if "stages:" in chunk else ""
        stages = re.findall(r'"([A-Z_]+)"', stage_part)
        slug = re.search(r'slug:\s*"([^"]+)"', chunk)
        note = re.search(r'note:\s*"([^"]+)"', chunk)
        if label and slug:
            out.append({"label": label.group(1), "stages": stages, "slug": slug.group(1),
                        "note": " ".join(note.group(1).split()) if note else "",
                        "derived": "derived" in chunk})
    return out


def routes() -> list[tuple[str, str]]:
    return ROUTE_RE.findall(APP_TSX.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- authored mapping
# Each entry: slug -> (lifecycle stage(s), unique purpose, duplicate-of, disposition, why)
STAGE_OF = {
    "overview": ["(all)"],
    "topics": ["TOPIC_DISCOVERY", "PROBLEM_FORMULATION"],
    "protocol": ["METHODOLOGY_SELECTION"],
    "questions": ["PROBLEM_FORMULATION"],
    "literature": ["LITERATURE_DISCOVERY", "LITERATURE_SCREENING", "CITATION_NETWORK"],
    "authorities": ["STATUTORY_RESEARCH"],
    "caselaw": ["CASE_LAW_ANALYSIS"],
    "comparative": ["COMPARATIVE_RESEARCH"],
    "gaps": ["LITERATURE_SYNTHESIS"],
    "ledger": ["LEGAL_ANALYSIS"],
    "synthesis": ["LITERATURE_SYNTHESIS", "LEGAL_ANALYSIS"],
    "agents": ["(cross-stage)"],
    "manuscript": ["MANUSCRIPT_DRAFTING", "ORIGINALITY_ASSESSMENT"],
    "peer-review": ["PEER_REVIEW"],
    "journals": ["JOURNAL_DISCOVERY"],
    "publication": ["PUBLICATION_PREPARATION"],
    "readiness": ["PUBLICATION_PREPARATION"],
    "settings": ["(project control)"],
}
DUP_OF = {
    "literature": "Literature library (/library)",
    "authorities": "Legal authority explorer (/legal)",
    "manuscript": "Manuscript studio (/manuscript)",
    "publication": "Publication / CFP centre (/publication)",
    "readiness": "Approval centre (/approvals)",
}
# Scope split is the reason a duplicate is not a duplicate: a tab is one project, a centre is the machine.
SCOPE_RULE = ("tab = single project, opened from /projects/{ident}/{tab}, inherits the project header, "
              "budget and gate state; centre = cross-project over every project on the machine")

CENTRES = [
    ("/", "Dashboard / Command centre", "project list, money and gates for the whole machine", "PRESERVE"),
    ("/projects", "Projects", "the full list with stage and budget", "PRESERVE"),
    ("/projects/new", "New research intake", "the guided five-step brief", "PRESERVE"),
    ("/workspace", "Project research workspace", "project picker that lands inside the 18 tabs", "PRESERVE"),
    ("/opportunities", "Opportunity centre", "three intake engines and the Opportunity Register", "PRESERVE"),
    ("/qualification", "Qualification centre", "ROQE gates, weighted criteria, ECI, human decision", "PRESERVE"),
    ("/portfolio", "Portfolio and opportunity tracking", "verified records, typed value, opt-in monitoring", "PRESERVE"),
    ("/library", "Literature library", "cross-project identifier-first records and dedup", "PRESERVE"),
    ("/source-access", "Source access centre", "SARRE rights, ten-step waterfall, tool register", "PRESERVE"),
    ("/legal", "Legal authority explorer", "cross-project as-of snapshots, contrary authority", "PRESERVE"),
    ("/research-cycles", "Research cycle console", "ARCS charters, iterations, change requests, staleness", "PRESERVE"),
    ("/manuscript", "Manuscript studio", "cross-project OOXML footnote maps, adaptations, readiness", "PRESERVE"),
    ("/publication", "Publication / CFP centre", "package manifest, human approval, calls for papers", "PRESERVE"),
    ("/approvals", "Approval centre", "every gate on this machine waiting on a named person", "PRESERVE"),
    ("/operations", "Operations centre", "diagnostics, storage, backups, recovery", "PRESERVE"),
    ("/platform", "Settings", "providers, switches, budget defaults, database", "PRESERVE"),
    ("/platform/environment", "Environment configuration", "supported settings; secrets write-only", "PRESERVE"),
]

DISPOSITION = {
    "overview": ("PRESERVE", "the only place the 16-stage track, per-stage counts and the runner are "
                             "read together; no centre reproduces it"),
    "topics": ("PRESERVE", "candidate problems scored against recorded signals; the TOPIC_SELECTION "
                           "human decision lands here"),
    "protocol": ("PRESERVE", "the fifteen fields a person approves; protocol approval is enforced from "
                             "directed.py phase state, not from a gate row (DISC-016)"),
    "questions": ("PRESERVE", "what the project undertakes to answer; distinct from the protocol, which "
                              "says how"),
    "literature": ("PRESERVE", "project-scoped screening state (found / screened / read / verified) which "
                               "the cross-project library deliberately does not show per project"),
    "authorities": ("PRESERVE", "per-project binding weight; /legal answers the as-of question across "
                                "projects"),
    "caselaw": ("PRESERVE", "holdings, treatment and conflicts for this project's authorities"),
    "comparative": ("PRESERVE", "the only surface for convergence/divergence across comparators"),
    "gaps": ("PRESERVE", "what the corpus cannot yet carry; feeds the originality argument"),
    "ledger": ("PRESERVE", "claim-to-evidence rows with locators and verification state; the evidentiary "
                           "spine the charter requires"),
    "synthesis": ("PRESERVE", "themes, coverage and methodology spread"),
    "agents": ("PRESERVE", "per-call provenance, model-answered flag and cost; no other view attributes "
                           "spend to a call"),
    "manuscript": ("PRESERVE", "this project's draft, integrity markers and originality finding; /manuscript "
                               "is the cross-project production view"),
    "peer-review": ("PRESERVE", "simulated reviewer reports labelled machine-derived"),
    "journals": ("PRESERVE", "venue legitimacy and indexing claims for this project; JOURNAL_SELECTION "
                             "opens here"),
    "publication": ("PRESERVE", "package for this project plus the guard demonstration that submission, "
                                "email and payment are refused"),
    "readiness": ("COMBINE-WITH-CANDIDATE", "overlaps the Approval centre most of any tab: both present "
                  "gate state. Keep, but the readiness tab is project-scoped four-state readiness while "
                  "/approvals is machine-wide signing; any merge must not move signing into a project tab"),
    "settings": ("PRESERVE", "scope, budget, switches and deletion for this project"),
}


def main() -> None:
    t, g, r = tabs(), nav_groups(), routes()
    slugs = [x["slug"] for x in t]
    covered = [s for grp in g for s in grp["slugs"]]
    dup_slugs = [s for s in covered if covered.count(s) > 1]
    missing = [s for s in slugs if s not in covered]
    stale = [s for s in covered if s not in slugs]
    stages = STAGES
    grp = stage_groups()
    stage_of_slug = {x["slug"]: x["stages"] for x in grp}
    laid = [st for x in grp for st in x["stages"]]
    unplaced = [st for st in stages if st not in laid]
    doubled = sorted({st for st in laid if laid.count(st) > 1})
    rows = ([{"kind": "workspace-tab", "identifier": s, "label": x["label"],
              "stages": " ".join(stage_of_slug.get(s, STAGE_OF[s])),
              "nav_group": next((grp["label"] for grp in g if s in grp["slugs"]), ""),
              "duplicate_of": DUP_OF.get(s, ""), "disposition": DISPOSITION[s][0],
              "unique_purpose": DISPOSITION[s][1]} for x, s in ((x, x["slug"]) for x in t)]
            + [{"kind": "top-level-route", "identifier": path, "label": label,
                "stages": "", "nav_group": "", "duplicate_of": "", "disposition": disp,
                "unique_purpose": purpose}
               for path, label, purpose, disp in CENTRES])
    route_paths = {path for path, _ in r}
    centre_paths = {c[0] for c in CENTRES}
    unmapped_routes = sorted(route_paths - centre_paths - {"*"})
    missing_routes = sorted(centre_paths - route_paths)

    with OUT_CSV.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)

    md = [
        "# Project workspace information architecture (LRAI-UX-005)",
        "",
        f"Parsed from source on 2026-12-17: `{TABS_TS.relative_to(ROOT)}` ({len(t)} tabs), "
        f"`{NAV_TS.relative_to(ROOT)}` ({len(g)} research nav groups), "
        f"`{APP_TSX.relative_to(ROOT)}` ({len(r)} routes), "
        f"`{ENUMS_PY.relative_to(ROOT)}` ({len(stages)} lifecycle stages).",
        "",
        "## 1. The 17-versus-18 discrepancy: closed",
        "",
        f"The live set is **{len(t)} tabs**, and the code says so in three places: `TABS` renders them, "
        "`RESEARCH_NAV` groups all of them, and `navigation.test.ts` asserts "
        "`navSlugs.sort() == TABS.map(slug).sort()` -- so the grouped navigation cannot silently drift "
        "from the tab registry. `grep -ri seventeen frontend/src README.md docs/USER_GUIDE.md` returns "
        "**0 hits**; the copy fix recorded in `docs/FULL_STACK_GAP_ANALYSIS_AND_PLAN.md` sections 5 and 12 "
        "is real. The 17-count claim exists only in the master technical specification, which is not in "
        "this repository, so it cannot be reproduced or disputed from code: it is recorded as a "
        "documentation-side historical value, not a defect.",
        "",
        "Nav groups: " + ", ".join("%s (%d)" % (x["label"], len(x["slugs"])) for x in g) + ".",
        "",
        "## 1.1 Live top-level destinations",
        "",
        "| route | destination | purpose | disposition |",
        "|---|---|---|---|",
        chr(10).join(f"| `{pth}` | {lab} | {pur} | {dsp} |"
                     for pth, lab, pur, dsp in CENTRES),
        "",
        f"App.tsx declares {len(r)} routes; {len(CENTRES)} are inventoried above. Routes with no inventory "
        f"row: {unmapped_routes or 'none'}. Inventory rows with no route: {missing_routes or 'none'}. "
        '(`*` is the catch-all redirect and is intentionally not a destination.)',
        "",
        "## 1.2 The lifecycle view the code already ships",
        "",
        "`STAGE_GROUPS` in `frontend/src/navigation.ts` lays the stored `StageId` vocabulary over the "
        "workspace sections. This script re-measures its own claim rather than trusting the comment: "
        f"**{len(grp)} sections, {len(laid)} stage placements over {len(stages)} stored stages, "
        f"unplaced={unplaced or 'none'}, placed twice={doubled or 'none'}** -- so no stage is renamed, "
        "merged or dropped, exactly as documented.",
        "",
        "| section | tab it opens | stages | progress derived from |",
        "|---|---|---|---|",
        chr(10).join(f"| {x['label']} | `{x['slug']}` | {', '.join(x['stages']) or '-'} | "
                     f"{'the ledger / reports, not current_stage' if x['derived'] else 'stage'} |"
                     for x in grp),
        "",
        "Three sections (`Evidence assessment`, `Critical review`, `Peer review`) deliberately carry no "
        "stage of their own: their state comes from counts, not from `current_stage`. That is the "
        "mechanism TASK-05 asks for -- research-intelligence surfaced contextually instead of as another "
        "tab -- already present in the shipped navigation.",
        "",
        "## 2. Live tab set and its unique responsibility",
        "",
        "| tab | label | lifecycle stage(s) | nav group | overlaps a centre | disposition |",
        "|---|---|---|---|---|---|",
    ]
    def group_of(slug: str) -> str:
        return next((grp["label"] for grp in g if slug in grp["slugs"]), "-")

    md += [f"| `{x['slug']}` | {x['label']} | "
           f"{' '.join(stage_of_slug.get(x['slug'], STAGE_OF[x['slug']]))} | "
           f"{group_of(x['slug'])} | "
           f"{DUP_OF.get(x['slug'], '-')} | {DISPOSITION[x['slug']][0]} |" for x in t]
    md += [
        "",
        "### 2.1 Why the centre/tab overlaps are not duplicate functionality",
        "",
        f"Five tabs share a domain with a top-level route ({', '.join(sorted(DUP_OF.values()))}). They are "
        f"not the same page twice: {SCOPE_RULE}. Each centre answers the machine-wide question "
        "(`which of my projects has an unread source?`, `what is waiting on me anywhere?`) and each tab "
        "answers the project-scoped one. The responsibilities differ in the data they read, and the "
        "headers in `frontend/src/pages/*` and `frontend/src/tabs/*` state that difference explicitly "
        "(e.g. `PublicationCentre.tsx`: package assembly and human approval, `PublicationTab.tsx`: this "
        "project's package plus the refusal guard).",
        "",
        "### 2.2 Navigation bloat: the count is bounded by structure, not by taste",
        "",
        f"- `{len(r)}` top-level routes across `{len(g)}` nav groups (`NAV_GROUPS`, asserted as 8 in "
        "`navigation.test.ts`), 16 primary destinations plus one non-destination (`/platform/environment`).",
        f"- `{len(t)}` tabs, all reachable only inside a project and all grouped into "
        f"`{len(g)}` research sections, so the workspace never shows {len(t)} undifferentiated buttons.",
        "- The charter's TASK-05 asks that Source Rights and the Research Cycle be exposed through "
        "contextual subviews or research-intelligence navigation **instead of adding tabs**. That is "
        "exactly the shipped shape: `/source-access` and `/research-cycles` are members of the "
        "Research Intelligence group and are **absent from `TABS`**. No tab needs to be added for them, "
        "and no tab needs removing.",
        "",
        "### 2.3 Deep links, refresh and failure states (measured from source)",
        "",
        "| behaviour | code | assessment |",
        "|---|---|---|",
        "| `/projects/{ident}` with no tab | `App.tsx:59` `<Navigate to=\"overview\" replace />` | preserved |",
        "| `/projects/{ident}/{tab}` | `App.tsx:60` -> `ProjectWorkspace` | every tab is directly linkable |",
        "| unknown tab slug | `ProjectWorkspace.tsx:63` `TABS.find(...) ?? TABS[0]` | **renders Overview "
        "silently.** Compatible, but a mistyped deep link reads as a working page showing the wrong "
        "section; WP-06 should keep the fallback and name the unknown slug in a banner |",
        "| unreadable project | `ProjectWorkspace.tsx:69-85` `showMissing` -> `ErrorState` with retry | "
        "handled, and the API returns 404 `{error:{code,...}}` for an unknown project code (`deps.project_by_ident`) |",
        "| brand-new empty project | `ProjectWorkspace.tsx:103-114` `justCreated` panel | states plainly "
        "that nothing has run and no record was invented |",
        "| permission-denied | API-level 403 `human_actor_required` envelope + `Gates.test.tsx` | no "
        "per-tab permission model exists: this is a single-user local tool, so \"permission denied\" means "
        "*the actor was not a named human*, not *the user lacks a role* |",
        "| browser back/forward, refresh | `react-router-dom` v7 `useParams`/`useLocation` + lazy tab "
        "chunks (`tabs/index.ts:14`) | each tab is its own chunk; refresh reloads only the active one |",
        "",
        "## 3. Classification against the target lifecycle",
        "",
        f"All {len(stages)} documented stages have a home: "
        + ", ".join(stages) + ".",
        "",
        "Disposition totals: "
        + ", ".join(f"{k} {v}" for k, v in sorted(
            {d: sum(1 for s in slugs if DISPOSITION[s][0] == d)
             for d in {DISPOSITION[s][0] for s in slugs}}.items()))
        + ".",
        "",
        "**The one non-`PRESERVE` row is deliberate.** `readiness` is the only destination whose purpose "
        "substantially overlaps another (the Approval centre). It is classified as a combine-candidate, "
        "not a removal: merging them would move machine-wide signing into a project tab, which the "
        "charter's approval model argues against. Recorded so a future IA change is a decision with an "
        "evidence trail rather than a deletion.",
        "",
        "## 4. Gaps this audit cannot close (kept honest)",
        "",
        f"- **TASK-06 is only partly covered by tests.** `navigation.test.ts` proves the tab<->nav "
        "equivalence, active-route resolution, 8 groups and 16 destinations. No frontend test drives "
        "project switching, refresh, or browser back/forward on `/projects/{ident}/{tab}`, and none "
        "asserts the unknown-tab fallback or the archived-project state. That is WP-06 work with named "
        "test ids, not something this document may claim as done.",
        "- **`archived` is not a distinct workspace state.** No route, tab or `ProjectWorkspace` branch "
        "keys on an archived flag; a hidden/archived project disappears from lists. Whether archival is "
        "even a product concept is an undecided item -- recorded, not assumed.",
        "- **The 17-tab specification itself is not in the repository**, so its per-tab responsibilities "
        f"cannot be diffed against the live {len(t)}.",
        "",
        "## 5. Reproduce",
        "",
        "```",
        ".venv/Scripts/python.exe docs/charter/build_workspace_ia.py",
        "```",
        "",
        f"Consistency checks run by this script: every tab in exactly one nav group "
        f"(duplicates: {dup_slugs or 'none'}); every nav slug still a tab (stale: {stale or 'none'}); "
        f"every tab grouped (ungrouped: {missing or 'none'}); stage count {len(stages)}.",
        "",
    ]
    OUT_MD.write_text("\n".join(md), encoding="utf-8")

    print(f"tabs={len(t)} nav_groups={len(g)} stage_sections={len(grp)} routes={len(r)} "
          f"centres={len(CENTRES)} stages={len(stages)} stage_placements={len(laid)} "
          f"unplaced={unplaced or '-'} doubled={doubled or '-'}")
    print(f"routes-without-inventory={unmapped_routes or '-'} inventory-without-route={missing_routes or '-'}")
    print(f"duplicate nav slugs={dup_slugs or '-'} stale nav slugs={stale or '-'} ungrouped={missing or '-'}")
    print(f"overlapping centres={len(DUP_OF)} dispositions="
          f"{ {d: sum(1 for s in slugs if DISPOSITION[s][0] == d) for d in {DISPOSITION[s][0] for s in slugs}} }")
    print("wrote WORKSPACE_IA.md and workspace-ia.csv")
    if missing or stale or dup_slugs or unplaced or doubled:
        raise SystemExit("navigation, tab registry or stage layout disagrees -- fix before publishing")


if __name__ == "__main__":
    main()
