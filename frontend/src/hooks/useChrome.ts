/**
 * The chrome state, held once for the whole application.
 *
 * Six reads describe the machine rather than any one tab: whether the backend answers, whether the
 * database is readable, what the local runtime said about the configured model, which providers are
 * switched on, which gates are waiting, and — inside a project — the overview the header and the
 * tabs both display. Layout refreshes them; everything else subscribes.
 *
 * Two properties matter more than the convenience. Each read settles on its own, so a dead Ollama
 * leaves the sidebar standing and shows one honest "unknown" instead of a blank page. And the project
 * overview is fetched *here*, not in the workspace, because a header that re-reads the same endpoint
 * the tab is already reading drifts out of step with it the moment anything is written.
 */
import { useSyncExternalStore } from "react";

import { ApiError, api } from "@/api/client";
import type {
  Health,
  ModelStatusView,
  PendingApprovals,
  ProjectOverview,
  ProvidersView,
  SettingsView,
} from "@/api/types";

export interface ChromeState {
  /** Project code carried by the current route, empty outside a workspace. */
  ident: string;
  health: Health | null;
  settings: SettingsView | null;
  model: ModelStatusView | null;
  providers: ProvidersView | null;
  approvals: PendingApprovals | null;
  project: ProjectOverview | null;
  loading: boolean;
  /** Only the backend read is reported as an error; the rest show as unknown in their own pill. */
  error: ApiError | null;
  stamp: number;
}

type ChromeKey = "health" | "settings" | "model" | "providers" | "approvals" | "project";

const EMPTY: ChromeState = {
  ident: "",
  health: null,
  settings: null,
  model: null,
  providers: null,
  approvals: null,
  project: null,
  loading: true,
  error: null,
  stamp: 0,
};

let state: ChromeState = EMPTY;
const listeners = new Set<() => void>();
/** Newest request per key, so a slow provider list cannot be overwritten by a stale one. */
const latest: Record<string, number> = {};

function patch(next: Partial<ChromeState>): void {
  state = { ...state, ...next };
  for (const notify of listeners) notify();
}

function subscribe(notify: () => void): () => void {
  listeners.add(notify);
  return () => listeners.delete(notify);
}

function asError(exc: unknown): ApiError {
  return exc instanceof ApiError ? exc : new ApiError(0, null, String(exc));
}

async function settle(
  key: ChromeKey,
  call: () => Promise<unknown>,
  onFail?: (error: ApiError) => void,
): Promise<void> {
  const mine = (latest[key] ?? 0) + 1;
  latest[key] = mine;
  try {
    const value = await call();
    if (latest[key] !== mine) return;
    patch({ [key]: value } as unknown as Partial<ChromeState>);
  } catch (exc) {
    if (latest[key] !== mine) return;
    const error = asError(exc);
    if (onFail) onFail(error);
    else patch({ [key]: null } as unknown as Partial<ChromeState>);
  }
}

/** Read everything the chrome displays. Called on route change and by every explicit "refresh". */
export function loadChrome(ident: string): Promise<void> {
  patch({ ident, loading: true, error: null });
  const work = [
    settle("health", () => api.system.health(), (error) => patch({ health: null, error })),
    settle("settings", () => api.system.settings()),
    settle("model", () => api.system.model()),
    settle("providers", () => api.system.providers()),
    settle("approvals", () => api.approvals.pending()),
  ];
  if (ident) work.push(settle("project", () => api.projects.overview(ident), () => patch({ project: null })));
  else patch({ project: null });
  return Promise.all(work).then(() => {
    patch({ loading: false, stamp: Date.now() });
  });
}

/** After a mutation: re-read the open project only, so a tab can refresh its own header numbers. */
export function refreshProject(): Promise<void> {
  const ident = state.ident;
  if (!ident) return Promise.resolve();
  return settle("project", () => api.projects.overview(ident), () => patch({ project: null }));
}

/** Re-read the switches and the runtime. Used by the refresh control in the status strip. */
export function refreshChrome(): Promise<void> {
  return loadChrome(state.ident);
}

export function useChrome(): ChromeState {
  return useSyncExternalStore(
    subscribe,
    () => state,
    () => state,
  );
}
