/**
 * The navigation the workbench is organised around, and the project it points at.
 *
 * Two groups, because the platform has two scopes. The platform group is the same whatever is
 * open; the research group only means something inside a project, so it deep-links into the
 * workspace tabs rather than inventing a second copy of them. A group is active when *any* of its
 * tabs is the current route — the sidebar says where you are, not merely where you clicked.
 */
import type { ProjectRow } from "@/api/types";

export interface NavItem {
  key: string;
  label: string;
  /** Absolute route, or a project route when the item is project-scoped. */
  to: string;
  /** Tabs that count as this item, so the workspace strip and the sidebar agree. */
  slugs: string[];
  hint: string;
}

export const PLATFORM_NAV: NavItem[] = [
  { key: "dashboard", label: "Dashboard", to: "/", slugs: [], hint: "every project on this machine, with its money and its gates" },
  { key: "projects", label: "My research projects", to: "/projects", slugs: [], hint: "the full list, with stage and budget" },
  { key: "new", label: "New research project", to: "/projects/new", slugs: [], hint: "the guided five-step brief" },
  { key: "approvals", label: "Approval centre", to: "/approvals", slugs: [], hint: "every gate waiting on a named person" },
  { key: "operations", label: "Operations", to: "/operations", slugs: [], hint: "diagnostics, storage, backups, recovery and maintenance" },
  { key: "platform", label: "Platform settings", to: "/platform", slugs: [], hint: "providers, switches, budget defaults, database" },
];

/** The research sections for one project. `to` is built against the open project. */
export const RESEARCH_NAV: Omit<NavItem, "to">[] = [
  { key: "overview", label: "Research overview", slugs: ["overview"], hint: "stage, counts, readiness and the pipeline" },
  { key: "design", label: "Brief and protocol", slugs: ["topics", "protocol", "questions"], hint: "the approved scope the work is measured against" },
  { key: "library", label: "Research library", slugs: ["literature"], hint: "records, screening, full text, dedup" },
  { key: "legal", label: "Legal knowledge", slugs: ["authorities", "caselaw", "comparative"], hint: "statutes, provisions, holdings and comparators" },
  { key: "evidence", label: "Evidence and claims", slugs: ["ledger", "gaps"], hint: "each claim with its support and verification state" },
  { key: "synthesis", label: "Research analytics", slugs: ["synthesis"], hint: "themes, coverage, methodology spread" },
  { key: "agents", label: "AI agent monitor", slugs: ["agents"], hint: "the twelve agents and whether a model actually answered" },
  { key: "manuscript", label: "Manuscripts", slugs: ["manuscript"], hint: "assembly, integrity, citations, exports" },
  { key: "review", label: "Peer review", slugs: ["peer-review"], hint: "simulated reviewer reports, stored as machine-derived" },
  { key: "journals", label: "Journal discovery", slugs: ["journals"], hint: "venues, legitimacy checks and fit — kept apart" },
  { key: "publication", label: "Publication packages", slugs: ["publication"], hint: "the package a person sends; nothing sends itself" },
  { key: "settings", label: "Project settings", slugs: ["settings"], hint: "scope, budget, switches and deletion" },
];

export function projectNav(ident: string): NavItem[] {
  return RESEARCH_NAV.map((item) => ({ ...item, to: `/projects/${ident}/${item.slugs[0]}` }));
}

export function activeKey(items: NavItem[], pathname: string, slug: string): string {
  for (const item of items) {
    if (item.to === pathname) return item.key;
  }
  return items.find((item) => item.slugs.includes(slug))?.key ?? "";
}

/**
 * The twelve workspace sections, laid over the sixteen stored `StageId`s.
 *
 * This is a view, not a vocabulary: no stage is renamed, merged or dropped, and all sixteen appear
 * exactly once below. Two sections have no stage of their own — evidence and critical review are
 * states of the ledger and the reports, so their progress is read from those counts rather than
 * from `current_stage`.
 */
export interface StageGroup {
  label: string;
  stages: string[];
  slug: string;
  note: string;
  /** Set when the section's state comes from a ledger rather than from a pipeline stage. */
  derived?: "evidence" | "review";
}

export const STAGE_GROUPS: StageGroup[] = [
  {
    label: "Research briefing",
    stages: ["TOPIC_DISCOVERY", "PROBLEM_FORMULATION", "METHODOLOGY_SELECTION"],
    slug: "overview",
    note: "the brief, the approved protocol and the questions the project undertakes to answer",
  },
  {
    label: "Literature and sources",
    stages: ["LITERATURE_DISCOVERY", "LITERATURE_SCREENING", "CITATION_NETWORK"],
    slug: "literature",
    note: "what was looked for, where, and what arrived with its screening state",
  },
  {
    label: "Legal research",
    stages: ["STATUTORY_RESEARCH", "LEGAL_ANALYSIS"],
    slug: "authorities",
    note: "instruments and provisions, with what may honestly be cited as binding",
  },
  {
    label: "Case law analysis",
    stages: ["CASE_LAW_ANALYSIS", "COMPARATIVE_RESEARCH"],
    slug: "caselaw",
    note: "holdings, judicial treatment and the comparator jurisdictions",
  },
  {
    label: "Evidence assessment",
    stages: [],
    slug: "ledger",
    derived: "evidence",
    note: "each claim against the support and locator that carry it — a ledger state, not a stage",
  },
  {
    label: "Synthesis",
    stages: ["LITERATURE_SYNTHESIS"],
    slug: "synthesis",
    note: "themes, coverage and the gaps the material cannot yet close",
  },
  {
    label: "Originality check",
    stages: ["ORIGINALITY_ASSESSMENT"],
    slug: "manuscript",
    note: "a bounded overlap reading; the platform never issues an originality certificate",
  },
  {
    label: "Critical review",
    stages: [],
    slug: "gaps",
    derived: "review",
    note: "unsupported propositions and recorded weaknesses — read, never accepted as settled",
  },
  {
    label: "Manuscript development",
    stages: ["MANUSCRIPT_DRAFTING"],
    slug: "manuscript",
    note: "argument, section order, citations and every placeholder still standing",
  },
  {
    label: "Peer review",
    stages: ["PEER_REVIEW"],
    slug: "peer-review",
    note: "simulated reviewer rounds, stored as machine-derived drafts",
  },
  {
    label: "Journal discovery",
    stages: ["JOURNAL_DISCOVERY"],
    slug: "journals",
    note: "legitimacy and fit kept apart, with the source and date of each claim",
  },
  {
    label: "Publication preparation",
    stages: ["PUBLICATION_PREPARATION"],
    slug: "publication",
    note: "the package and the human decision to send it; nothing submits or pays here",
  },
];

export interface ProjectFacts {
  ident: string;
  project: ProjectRow | null;
  spent: number;
  ceiling: number;
  remaining: number;
  gates: number;
}
