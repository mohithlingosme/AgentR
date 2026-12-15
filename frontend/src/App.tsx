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
const NewProjectWizard = page(() => import("@/pages/NewProjectWizard"), "NewProjectWizard");
const OperationsPage = page(() => import("@/pages/OperationsPage"), "OperationsPage");
const PlatformSettings = page(() => import("@/pages/PlatformSettings"), "PlatformSettings");
const ProjectWorkspace = page(() => import("@/pages/ProjectWorkspace"), "ProjectWorkspace");
const ProjectsPage = page(() => import("@/pages/ProjectsPage"), "ProjectsPage");

export default function App() {
  return (
    <Layout>
      <Suspense fallback={<Loading />}>
        <Routes>
          <Route path="/" element={<Dashboard />} />
          <Route path="/projects" element={<ProjectsPage />} />
          <Route path="/projects/new" element={<NewProjectWizard />} />
          <Route path="/approvals" element={<ApprovalCentre />} />
          <Route path="/operations" element={<OperationsPage />} />
          <Route path="/platform" element={<PlatformSettings />} />
          <Route path="/projects/:ident" element={<Navigate to="overview" replace />} />
          <Route path="/projects/:ident/:tab" element={<ProjectWorkspace />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Suspense>
    </Layout>
  );
}
