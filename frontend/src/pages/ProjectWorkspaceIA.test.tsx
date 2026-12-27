/**
 * LRAI-UX-005 / TASK-06: the workspace navigation contract, tested rather than described.
 *
 * Deep links, the project-scoped tab route, browser back, project switching, an unreadable project and
 * the brand-new-project state are the behaviours a researcher actually relies on. The eighteen tab
 * bodies are replaced with stubs so this file measures *navigation* (which section mounts for which
 * URL) instead of re-testing each section's own data work; the registry itself is imported unchanged,
 * so a tab added to `@/tabs` without a route, or a slug that stops resolving, fails here.
 */
import { act } from "react";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ChromeState } from "@/hooks/useChrome";
import { TABS } from "@/tabs";

const chrome = vi.hoisted(() => ({ current: null as unknown }));

vi.mock("@/hooks/useChrome", () => ({
  loadChrome: vi.fn(() => Promise.resolve()),
  refreshChrome: vi.fn(() => Promise.resolve()),
  refreshProject: vi.fn(() => Promise.resolve()),
  useChrome: () => chrome.current,
}));

vi.mock("@/tabs", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/tabs")>();
  return {
    ...actual,
    TABS: actual.TABS.map((entry) => {
      const Stub = () => <div data-testid="section">{`section:${entry.slug}`}</div>;
      return { ...entry, component: Stub };
    }),
  };
});

import App from "@/App";
import { loadChrome } from "@/hooks/useChrome";

const overview = {
  project: {
    code: "PRJ-1",
    title: "Anti-suit injunctions in Indian courts",
    jurisdiction: "IN",
    comparator_jurisdictions: ["UK"],
    budget_spent_inr: 0,
    budget_max_inr: 500,
    publication_readiness: 0.2,
    is_sample_data: false,
  },
  stage: { index: 4, current: "LITERATURE_SCREENING", stages: ["TOPIC_DISCOVERY", "PROBLEM_FORMULATION", "LITERATURE_SCREENING"] },
  counts: { sources: 12, sources_verified: 3, claims: 5 },
  pending_approval_count: 2,
  budget: { spent_inr: 0, budget_max_inr: 500 },
};

function chromeState(over: unknown = overview, extra: Record<string, unknown> = {}): ChromeState {
  return {
    ident: "PRJ-1",
    health: { service: "legalresearch", version: "1.3.0", offline_mode: true, database: "ok", counts: {}, fts: {} },
    settings: { network: "off", security: "local", text_to_llm: "off" },
    model: { configured: { reason: "" }, listing: { error: "" }, note: "", fix: "",
             status: "none", inference_possible: false },
    providers: { enabled: 3, paid_apis_allowed: false, providers: [] },
    approvals: { count: 2, decidable_by: "a named human" },
    project: over,
    loading: false,
    error: null,
    stamp: 0,
    ...extra,
  } as unknown as ChromeState;
}

function renderAt(path: string, state: unknown = null) {
  return render(
    <MemoryRouter initialEntries={[{ pathname: path, state }]}>
      <App />
    </MemoryRouter>,
  );
}

async function section(expected: string) {
  const node = await screen.findByTestId("section");
  expect(node.textContent).toBe(expected);
  return node;
}

beforeEach(() => {
  chrome.current = chromeState();
  vi.mocked(loadChrome).mockClear();
});

afterEach(() => {
  cleanup();
});

describe("workspace deep links", () => {
  it("mounts the section named by the URL for every tab in the registry", async () => {
    for (const entry of TABS) {
      cleanup();
      chrome.current = chromeState();
      renderAt(`/projects/PRJ-1/${entry.slug}`);
      await section(`section:${entry.slug}`);
      const nav = await screen.findByRole("navigation", { name: "Project sections" });
      const chip = within(nav).getByRole("link", { name: entry.label });
      expect(chip.getAttribute("aria-current")).toBe("page");
      expect(chip.getAttribute("href")).toBe(`/projects/PRJ-1/${entry.slug}`);
    }
  });

  it("exposes exactly one current section, whatever the tab count", async () => {
    renderAt(`/projects/PRJ-1/ledger`);
    await section("section:ledger");
    const nav = await screen.findByRole("navigation", { name: "Project sections" });
    const links = within(nav).getAllByRole("link");
    expect(links.filter((link) => link.getAttribute("aria-current") === "page")).toHaveLength(1);
    expect(links).toHaveLength(TABS.length);
  });

  it("redirects a bare project link to the first workspace", async () => {
    renderAt("/projects/PRJ-1");
    await section("section:overview");
  });

  it("falls back to the first workspace for a slug that is not in the registry", async () => {
    renderAt("/projects/PRJ-1/not-a-real-section");
    await section("section:overview");
    const nav = await screen.findByRole("navigation", { name: "Project sections" });
    expect(within(nav).getAllByRole("link").length).toBe(TABS.length);
  });
});

describe("workspace history and project switching", () => {
  it("clicking a section chip changes the mounted section", async () => {
    renderAt("/projects/PRJ-1/overview");
    await section("section:overview");
    const nav = await screen.findByRole("navigation", { name: "Project sections" });
    fireEvent.click(within(nav).getByRole("link", { name: "Evidence ledger" }));
    await section("section:ledger");
  });

  it("browser back returns to the section the researcher was reading", async () => {
    let back: ((delta: number) => void) | null = null;
    function Probe() {
      back = useNavigate();
      return null;
    }
    render(
      <MemoryRouter initialEntries={["/projects/PRJ-1/overview"]}>
        <Probe />
        <App />
      </MemoryRouter>,
    );
    await section("section:overview");
    const nav = await screen.findByRole("navigation", { name: "Project sections" });
    fireEvent.click(within(nav).getByRole("link", { name: "Evidence ledger" }));
    await section("section:ledger");
    fireEvent.click(within(nav).getByRole("link", { name: "AI agent monitor" }));
    await section("section:agents");
    await act(async () => {
      back?.(-1);
    });
    await section("section:ledger");
  });

  it("re-reads chrome for the project named by the route, not the one already open", async () => {
    renderAt("/projects/PRJ-1/overview");
    await section("section:overview");
    const nav = await screen.findByRole("navigation", { name: "Project sections" });
    fireEvent.click(within(nav).getByRole("link", { name: "Evidence ledger" }));
    await section("section:ledger");
    expect(vi.mocked(loadChrome).mock.calls.some(([ident]) => ident === "PRJ-1")).toBe(true);
    cleanup();
    chrome.current = chromeState({ ...overview.project, code: "PRJ-2" });
    renderAt("/projects/PRJ-2/ledger");
    await section("section:ledger");
    expect(vi.mocked(loadChrome).mock.calls.at(-1)?.[0]).toBe("PRJ-2");
    const later = await screen.findByRole("navigation", { name: "Project sections" });
    expect(within(later).getByRole("link", { name: "Readiness & gates" }).getAttribute("href"))
      .toBe("/projects/PRJ-2/readiness");
  });
});

describe("workspace states that are not a normal page", () => {
  it("says which project could not be read instead of showing an empty workspace", async () => {
    chrome.current = chromeState(null, {
      ident: "PRJ-404",
      loading: false,
      error: new Error("no research project matching PRJ-404 could be read"),
    });
    renderAt("/projects/PRJ-404/ledger");
    const named = await screen.findAllByText(/PRJ-404/i);
    expect(named.length).toBeGreaterThan(0);
    expect(screen.queryByTestId("section")).toBeNull();
  });

  it("tells a brand-new project that nothing has run in it yet", async () => {
    renderAt("/projects/PRJ-1/overview", { justCreated: true });
    await section("section:overview");
    expect(await screen.findByText("created a moment ago")).toBeTruthy();
    expect(screen.getByText(/nothing has run in it yet/i)).toBeTruthy();
  });

  it("keeps the header numbers honest about what a machine may not do", async () => {
    renderAt("/projects/PRJ-1/overview");
    await section("section:overview");
    expect((await screen.findAllByText("gates waiting")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("nothing here can be approved by a machine").length)
      .toBeGreaterThan(0);
  });
});
