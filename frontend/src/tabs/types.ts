import type { ReactElement } from "react";

import type { ProjectSummary } from "@/api/types";

export interface TabProps {
  /** Project code or numeric id, exactly as the URL carries it. */
  ident: string;
  /** The header's cached project row, when it has loaded. */
  project: ProjectSummary | null;
  /** Call after any mutation so the header re-reads counts, gates and budget. */
  onChanged: () => void;
}

export type TabComponent = (props: TabProps) => ReactElement;
