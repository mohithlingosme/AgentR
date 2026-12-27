import { lazy } from "react";
import type { ComponentType } from "react";

import type { TabProps } from "@/tabs/types";

/**
 * The eighteen project workspaces, in the order a researcher meets them.
 *
 * Each tab is its own chunk, loaded when the tab is opened. Otherwise the whole workbench ships as
 * one ~1 MB script, and this is a local app with no CDN and a CPU-only browser to parse it in.
 */
const tab = (load: () => Promise<{ [name: string]: unknown }>, name: string) =>
  lazy(() => load().then((module) => ({ default: module[name] as ComponentType<TabProps> })));

export interface TabDefinition {
  slug: string;
  label: string;
  component: ComponentType<TabProps>;
  /** What the tab is for, shown under the heading. */
  hint: string;
}

export const TABS: TabDefinition[] = [
  { slug: "overview", label: "Overview", component: tab(() => import("@/tabs/OverviewTab"), "OverviewTab"), hint: "stage, counts, gates and the pipeline runner" },
  { slug: "topics", label: "Topic discovery", component: tab(() => import("@/tabs/TopicsTab"), "TopicsTab"), hint: "candidate problems, scored against recorded signals" },
  { slug: "protocol", label: "Research protocol", component: tab(() => import("@/tabs/ProtocolTab"), "ProtocolTab"), hint: "the fifteen fields a researcher approves before work starts" },
  { slug: "questions", label: "Research questions", component: tab(() => import("@/tabs/QuestionsTab"), "QuestionsTab"), hint: "what the project undertakes to answer" },
  { slug: "literature", label: "Literature", component: tab(() => import("@/tabs/LiteratureTab"), "LiteratureTab"), hint: "records, screening, full text, dedup, citation network" },
  { slug: "authorities", label: "Legal authorities", component: tab(() => import("@/tabs/AuthoritiesTab"), "AuthoritiesTab"), hint: "statutes and provisions, with what may be cited as binding" },
  { slug: "caselaw", label: "Case law", component: tab(() => import("@/tabs/CaseLawTab"), "CaseLawTab"), hint: "holdings, treatment and conflicts" },
  { slug: "comparative", label: "Comparative research", component: tab(() => import("@/tabs/ComparativeTab"), "ComparativeTab"), hint: "convergence and divergence across jurisdictions" },
  { slug: "gaps", label: "Research gaps", component: tab(() => import("@/tabs/GapsTab"), "GapsTab"), hint: "what the literature and the ledger cannot yet carry" },
  { slug: "ledger", label: "Evidence ledger", component: tab(() => import("@/tabs/EvidenceLedgerTab"), "EvidenceLedgerTab"), hint: "every claim with its support, locator and verification state" },
  { slug: "synthesis", label: "Research synthesis", component: tab(() => import("@/tabs/SynthesisTab"), "SynthesisTab"), hint: "themes, coverage and methodology spread" },
  { slug: "agents", label: "AI agent monitor", component: tab(() => import("@/tabs/AgentsTab"), "AgentsTab"), hint: "which agent ran, whether a model answered, and what each call cost" },
  { slug: "manuscript", label: "Manuscript", component: tab(() => import("@/tabs/ManuscriptTab"), "ManuscriptTab"), hint: "assembly, integrity checks, originality, citations and exports" },
  { slug: "peer-review", label: "Peer review", component: tab(() => import("@/tabs/PeerReviewTab"), "PeerReviewTab"), hint: "simulated reviewer reports, stored as machine-derived" },
  { slug: "journals", label: "Journal discovery", component: tab(() => import("@/tabs/JournalsTab"), "JournalsTab"), hint: "venues with verified indexing claims and legitimacy checks" },
  { slug: "publication", label: "Publication", component: tab(() => import("@/tabs/PublicationTab"), "PublicationTab"), hint: "submission package and human-recorded outcomes" },
  { slug: "readiness", label: "Readiness & gates", component: tab(() => import("@/tabs/ReadinessTab"), "ReadinessTab"), hint: "four-state readiness, human approval, evidence review, unified packets and feedback" },
  { slug: "settings", label: "Project settings", component: tab(() => import("@/tabs/ProjectSettingsTab"), "ProjectSettingsTab"), hint: "scope, budget, switches and deletion" },
];
