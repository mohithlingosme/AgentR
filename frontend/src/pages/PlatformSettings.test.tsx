import { render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

const apiMock = vi.hoisted(() => ({
  system: {
    settings: vi.fn(),
    providers: vi.fn(),
    schema: vi.fn(),
    capabilities: vi.fn(),
    dataTransfer: vi.fn(),
  },
  jobs: { scheduler: vi.fn() },
}));

vi.mock("@/api/client", () => {
  class ApiError extends Error {
    status: number;
    code: string;
    kind: string;
    requestId: string;
    fields: unknown;
    details: Record<string, unknown>;
    constructor(status: number, payload: unknown, fallback: string) {
      const error = (payload as { error?: { message?: string } } | null)?.error;
      super(error?.message || fallback);
      this.status = status;
      this.code = "unknown_error";
      this.kind = "";
      this.requestId = "";
      this.fields = null;
      this.details = {};
    }
  }
  return { ApiError, api: apiMock, getActor: () => ({ name: "Asha Rao", kind: "USER" as const }), setActor: vi.fn() };
});

vi.mock("@/components/ResearcherProfile", () => ({
  ResearcherProfilePanel: () => <div data-testid="profile-stub" />,
}));
vi.mock("@/components/ResearchIntelligenceConsole", () => ({
  ResearchIntelligenceConsole: () => <div data-testid="intel-stub" />,
}));

import { PlatformSettings } from "@/pages/PlatformSettings";

const provider = (id: string, enabled: boolean) => ({
  id,
  label: id,
  enabled,
  cost_class: "FREE",
  capabilities: ["search"],
  requires_key: false,
  key_configured: false,
  note: "",
  homepage: "",
  docs_url: "",
  terms_url: "",
  offline_mode: true,
  min_interval_ms: 500,
});

const settings = {
  status: "ok",
  redaction: "redacted",
  budget: {
    default_project_budget_inr: 0,
    default_paid_api_budget_inr: 0,
    max_single_paid_call_inr: 0,
    spend_warning_threshold: 0.8,
    require_approval_for_any_paid_call: true,
  },
  network: { offline_mode: true, allow_paid_apis: false, max_requests_per_run: 10 },
  text_to_llm: {
    backend: "none",
    model: "",
    base_url: "",
    timeout_seconds: 120,
    max_output_tokens: 4096,
    temperature: 0.2,
    auto_run_llm_tasks: false,
    allow_manuscript_text_to_external_llm: false,
  },
  uploads: { upload_max_mb: 25, allow_upload_extensions: [".pdf"] },
  security: { api_require_key: false, api_access_key: "", database_path: "", export_dir: "" },
  audit_retention_days: 30,
  paid_providers_enabled: [],
  flags: {},
};

const providers = {
  status: "ok",
  offline_mode: true,
  paid_apis_allowed: false,
  assertion: "every adapter is non-chargeable",
  providers: [provider("openalex", true), provider("crossref", false)],
  enabled: ["openalex"],
};

const schema = {
  status: "ok",
  current_version: 7,
  head_version: 7,
  applied: [],
  pending: [],
  modified_steps: [],
  drift: { missing_tables: [], missing_columns: {}, missing_indexes: {} },
  table_count: 52,
  up_to_date: true,
  note: "",
  policy: "",
  startup_behaviour: "",
};

const scheduler = {
  status: "ok",
  library_installed: false,
  library_version: "",
  switch: "",
  switch_value: "",
  running: false,
  enabled_jobs: 0,
  fallback: "",
  note: "",
  how_to_enable: "",
  guarantee: "",
};

const capabilities = {
  status: "ok",
  read_only: true,
  generated_at: "2026-12-16T00:00:00+00:00",
  network: { offline_mode: true, allow_paid_apis: false },
  providers: {
    count: 2,
    enabled: ["openalex"],
    assertion: "every adapter in this registry is FREE / FREE_KEY_REQUIRED / LOCAL / HUMAN",
    credential_values_included: false,
    providers: [provider("openalex", true), provider("crossref", false)],
  },
  budget: {
    defaults: {
      project_budget_inr: 0,
      paid_api_budget_inr: 0,
      max_single_paid_call_inr: 0,
      spend_warning_threshold: 0.8,
      require_approval_for_any_paid_call: true,
    },
    network: { offline_mode: true, allow_paid_apis: false },
    project_count: 1,
    truncated: false,
    zero_budget_projects: 1,
    projects: [
      {
        project_id: 1,
        code: "ZERO-BUDGET-1",
        title: "Zero budget project",
        currency: "INR",
        budget_max_inr: 0,
        spent_inr: 0,
        committed_inr: 0,
        estimated_inr: 0,
        remaining_inr: 0,
        paid_api_budget_inr: 0,
        paid_api_spent_inr: 0,
        paid_api_remaining_inr: 0,
        paid_apis_enabled: false,
        zero_budget: true,
      },
    ],
    note: "budgets are shown as recorded; a zero budget is displayed as zero",
  },
  environment: {
    status: "ok",
    config_file: ".env",
    config_exists: false,
    setting_count: 74,
    group_count: 8,
    groups: ["general"],
    restart_required: true,
    pending: ["LRP_ALLOW_PAID_APIS"],
    invalid: [],
    message: "restart required",
    values_included: false,
    secrets_exposed: false,
    note: "only setting names and status labels are included",
  },
  backups: {
    count: 0,
    healthy: false,
    age_hours: null,
    retention: 10,
    latest: null,
    how: "SQLite online backup API",
    note: "listing only",
  },
  note: "read-only snapshot: querying it sends no provider requests",
};

const transfer = {
  local_by_default: true,
  destination: {
    backend: "ollama",
    base_url: "http://127.0.0.1:11434",
    host: "127.0.0.1",
    model: "qwen2.5:7b-instruct",
    external: false,
    destination_id: "ollama:http://127.0.0.1:11434",
  },
  data_categories: [
    {
      id: "manuscript",
      label: "Unpublished manuscript text",
      description: "Draft sections and paragraphs.",
      approval_gate: "EXTERNAL_MODEL_UPLOAD",
      global_switch: "allow_manuscript_text_to_external_llm",
      global_switch_enabled: false,
      default: "local_only_until_approved",
      approval: {
        state: "PENDING",
        approval_version: null,
        approval_id: null,
        decided_by: "",
        decided_at: null,
        expires_at: null,
        scope: null,
        valid_for_this_destination: false,
      },
    },
  ],
  purpose: "AI-assisted legal research",
  terms: {
    external: false,
    retention: "local runtime only; nothing leaves this machine",
    training: "not applicable; no third party receives the text",
    known: true,
  },
  restricted_document_count: 0,
  approval_rule: "an APPROVED record must match the destination id and the data category",
  note: "nothing is transferred by reading this disclosure",
};

describe("PlatformSettings capability and budget visibility", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    apiMock.system.settings.mockResolvedValue(settings);
    apiMock.system.providers.mockResolvedValue(providers);
    apiMock.system.schema.mockResolvedValue(schema);
    apiMock.system.capabilities.mockResolvedValue(capabilities);
    apiMock.system.dataTransfer.mockResolvedValue(transfer);
    apiMock.jobs.scheduler.mockResolvedValue(scheduler);
  });

  it("shows the external transfer disclosure before any model call", async () => {
    render(
      <MemoryRouter>
        <PlatformSettings />
      </MemoryRouter>,
    );
    const title = await screen.findByText("External transfer disclosure");
    const panel = title.closest("section") ?? title.parentElement?.parentElement;
    expect(panel).not.toBeNull();
    expect(await screen.findByText("ollama:http://127.0.0.1:11434")).toBeTruthy();
    expect(within(panel as HTMLElement).getByText("local only")).toBeTruthy();
    expect(within(panel as HTMLElement).getByText("local runtime only; nothing leaves this machine")).toBeTruthy();
    expect(within(panel as HTMLElement).getByText("manuscript")).toBeTruthy();
    expect(within(panel as HTMLElement).getByText("EXTERNAL_MODEL_UPLOAD")).toBeTruthy();
    expect(within(panel as HTMLElement).getByText(/PENDING · no approval record/)).toBeTruthy();
    expect(apiMock.system.dataTransfer).toHaveBeenCalledTimes(1);
  });

  it("shows zero budgets explicitly and matches the provider registry count", async () => {
    render(
      <MemoryRouter>
        <PlatformSettings />
      </MemoryRouter>,
    );

    const title = await screen.findByText("Capability and budget snapshot");
    const panel = title.closest("section") ?? title.parentElement?.parentElement;
    expect(panel).not.toBeNull();
    expect(await screen.findByText("ZERO-BUDGET-1")).toBeTruthy();
    expect(screen.getByText("zero budget")).toBeTruthy();
    expect(screen.getAllByText("₹0").length).toBeGreaterThan(0);
    expect(within(panel as HTMLElement).getByText("1 of 2 enabled")).toBeTruthy();
    expect(screen.getByText("LRP_ALLOW_PAID_APIS")).toBeTruthy();
    expect(screen.getByText(/74 allowlisted settings in 8 groups/)).toBeTruthy();
    expect(screen.getByText(/no verified-format backup on disk/)).toBeTruthy();
    expect(screen.getAllByText(/sends no provider request/).length).toBeGreaterThan(0);
    expect(apiMock.system.capabilities).toHaveBeenCalledTimes(1);
  });

  it("marks the snapshot read-only and does not offer mutation controls in that panel", async () => {
    render(
      <MemoryRouter>
        <PlatformSettings />
      </MemoryRouter>,
    );
    const title = await screen.findByText("Capability and budget snapshot");
    const panel = title.closest("section") ?? title.parentElement?.parentElement;
    await waitFor(() => expect(screen.getByText("read-only")).toBeTruthy());
    expect(panel?.textContent).not.toMatch(/save configuration|delete|restore backup/i);
  });
});
