import { lazy, Suspense } from "react";
import type { ComponentType } from "react";
import { Navigate, Route, Routes } from "react-router-dom";

import { Layout } from "@/components/Layout";
import { Loading } from "@/components/ui";

/**
 * Pages mount on demand.
 *
 * Six of them exist and a researcher uses one at a time; loading the creation wizard, the approval
 * centre and every workspace on the first paint of the dashboard only delays the thing they opened
 * the app to see.
 */
const page = (load: () => Promise<{ [name: string]: unknown }>, name: string) =>
  lazy(() => load().then((module) => ({ default: module[name] as ComponentType })));

const ApprovalCentre = page(() => import("@/pages/ApprovalCentre"), "ApprovalCentre");
const Dashboard = page(() => import("@/pages/Dashboard"), "Dashboard");
const EnvironmentConfiguration = page(() => import("@/pages/EnvironmentConfiguration"), "EnvironmentConfiguration");
const NewProjectWizard = page(() => import("@/pages/NewProjectWizard"), "NewProjectWizard");
const OperationsPage = page(() => import("@/pages/OperationsPage"), "OperationsPage");
const PlatformSettings = page(() => import("@/pages/PlatformSettings"), "PlatformSettings");
const ProjectWorkspace = page(() => import("@/pages/ProjectWorkspace"), "ProjectWorkspace");
const ProjectsPage = page(() => import("@/pages/ProjectsPage"), "ProjectsPage");
const OpportunityCentre = page(() => import("@/pages/OpportunityCentre"), "OpportunityCentre");
const QualificationCentre = page(() => import("@/pages/QualificationCentre"), "QualificationCentre");
const PortfolioPage = page(() => import("@/pages/PortfolioPage"), "PortfolioPage");
const WorkspaceLauncher = page(() => import("@/pages/WorkspaceLauncher"), "WorkspaceLauncher");
const LibraryPage = page(() => import("@/pages/LibraryPage"), "LibraryPage");
const SourceAccessCentre = page(() => import("@/pages/SourceAccessCentre"), "SourceAccessCentre");
const LegalAuthorityExplorer = page(() => import("@/pages/LegalAuthorityExplorer"), "LegalAuthorityExplorer");
const ResearchCycleConsole = page(() => import("@/pages/ResearchCycleConsole"), "ResearchCycleConsole");
const ManuscriptStudio = page(() => import("@/pages/ManuscriptStudio"), "ManuscriptStudio");
const PublicationCentre = page(() => import("@/pages/PublicationCentre"), "PublicationCentre");

export default function App() {
  return (
    <Layout>
      <Suspense fallback={<Loading />}>
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/projects" element={<ProjectsPage />} />
          <Route path="/projects/new" element={<NewProjectWizard />} />
          <Route path="/opportunities" element={<OpportunityCentre />} />
          <Route path="/qualification" element={<QualificationCentre />} />
          <Route path="/portfolio" element={<PortfolioPage />} />
          <Route path="/workspace" element={<WorkspaceLauncher />} />
          <Route path="/library" element={<LibraryPage />} />
          <Route path="/source-access" element={<SourceAccessCentre />} />
          <Route path="/legal" element={<LegalAuthorityExplorer />} />
          <Route path="/research-cycles" element={<ResearchCycleConsole />} />
          <Route path="/manuscript" element={<ManuscriptStudio />} />
          <Route path="/publication" element={<PublicationCentre />} />
          <Route path="/approvals" element={<ApprovalCentre />} />
          <Route path="/operations" element={<OperationsPage />} />
          <Route path="/platform" element={<PlatformSettings />} />
          <Route path="/platform/environment" element={<EnvironmentConfiguration />} />
          <Route path="/projects/:ident" element={<Navigate to="overview" replace />} />
          <Route path="/projects/:ident/:tab" element={<ProjectWorkspace />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Suspense>
    </Layout>
  );
}
