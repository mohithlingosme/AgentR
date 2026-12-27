import { describe, expect, it } from "vitest";

import { DESTINATIONS, NAV_GROUPS, PLATFORM_NAV, RESEARCH_NAV, activeKey, projectNav } from "@/navigation";
import { TABS } from "@/tabs";

describe("navigation smoke", () => {
  it("keeps platform routes unique and includes settings and environment", () => {
    expect(new Set(PLATFORM_NAV.map((item) => item.key)).size).toBe(PLATFORM_NAV.length);
    expect(new Set(PLATFORM_NAV.map((item) => item.to)).size).toBe(PLATFORM_NAV.length);
    expect(PLATFORM_NAV.map((item) => item.to)).toEqual(
      expect.arrayContaining(["/platform", "/platform/environment", "/approvals"]),
    );
  });

  it("covers every workspace tab exactly once in the research navigation", () => {
    const navSlugs = RESEARCH_NAV.flatMap((item) => item.slugs);
    expect(new Set(navSlugs).size).toBe(navSlugs.length);
    expect([...navSlugs].sort()).toEqual(TABS.map((tab) => tab.slug).sort());
  });

  it("resolves the active item from the current route", () => {
    expect(activeKey(PLATFORM_NAV, "/platform/environment", "")).toBe("environment");
    expect(activeKey(projectNav("P-1"), "/projects/P-1/readiness", "readiness")).toBe("readiness");
    expect(activeKey(projectNav("P-1"), "/projects/P-1/overview", "overview")).toBe("overview");
    expect(activeKey(PLATFORM_NAV, "/not-a-route", "unknown")).toBe("");
  });

  it("declares the eight nav groups and sixteen primary destinations from the brief", () => {
    expect(NAV_GROUPS.map((group) => group.label)).toEqual([
      "Dashboard",
      "Opportunities",
      "Projects",
      "Research Intelligence",
      "Manuscripts & Publication",
      "Approvals",
      "Operations",
      "Settings",
    ]);
    expect(DESTINATIONS).toHaveLength(16);
    expect(new Set(DESTINATIONS.map((item) => item.to)).size).toBe(16);
    expect(NAV_GROUPS.flatMap((group) => group.items)).toHaveLength(PLATFORM_NAV.length);
    for (const group of NAV_GROUPS) {
      expect(group.items.length).toBeGreaterThan(0);
      for (const item of group.items) expect(item.group).toBe(group.key);
    }
    const routes = DESTINATIONS.map((item) => item.to);
    expect(routes).toEqual(expect.arrayContaining([
      "/", "/opportunities", "/qualification", "/portfolio", "/projects", "/projects/new",
      "/workspace", "/library", "/source-access", "/legal", "/research-cycles", "/manuscript",
      "/publication", "/approvals", "/operations", "/platform",
    ]));
    expect(activeKey(PLATFORM_NAV, "/opportunities", "")).toBe("opportunities");
    expect(activeKey(PLATFORM_NAV, "/source-access", "")).toBe("source-access");
    expect(activeKey(PLATFORM_NAV, "/platform/environment", "")).toBe("environment");
  });
});
