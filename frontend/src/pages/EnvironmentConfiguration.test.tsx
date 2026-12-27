import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type {
  EnvironmentConfigView,
  EnvironmentMutationView,
  EnvironmentSettingView,
  EnvironmentValidateView,
} from "@/api/types";

const apiMock = vi.hoisted(() => ({
  environment: {
    overview: vi.fn(),
    validate: vi.fn(),
    update: vi.fn(),
    clear: vi.fn(),
  },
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
      const error = (payload as { error?: { message?: string; code?: string } } | null)?.error;
      super(error?.message || fallback);
      this.status = status;
      this.code = error?.code || "unknown_error";
      this.kind = "";
      this.requestId = "";
      this.fields = null;
      this.details = {};
    }
  }
  return {
    ApiError,
    api: apiMock,
    getActor: () => ({ name: "Asha Rao", kind: "USER" as const }),
    setActor: vi.fn(),
  };
});

import { EnvironmentConfiguration } from "@/pages/EnvironmentConfiguration";

function setting(overrides: Partial<EnvironmentSettingView>): EnvironmentSettingView {
  return {
    env_name: "LRP_ALLOW_PAID_APIS",
    field: "allow_paid_apis",
    group: "network",
    label: "Allow paid APIs",
    description: "Global permission for chargeable provider calls.",
    input_type: "boolean",
    secret: false,
    required: false,
    default: false,
    validation: { type: "boolean", rules: ["true or false"] },
    restart_required: true,
    configured: false,
    source: "default",
    in_environment: false,
    in_dotenv: false,
    pending_restart: false,
    status: "applied",
    status_label: "Default in use",
    validation_errors: [],
    value: false,
    ...overrides,
  };
}

const SECRET = setting({
  env_name: "LRP_API_ACCESS_KEY",
  field: "api_access_key",
  group: "security",
  label: "API access key",
  description: "Write-only key for API access.",
  input_type: "password",
  secret: true,
  configured: true,
  secret_status: "configured",
  status: "saved_restart_required",
  status_label: "Saved, restart required",
  pending_restart: true,
  value: undefined,
});

const BOOLEAN = setting({});

const OVERVIEW: EnvironmentConfigView = {
  status: "ok",
  config_file: ".env",
  config_exists: true,
  config_file_error: "",
  groups: [
    {
      id: "network",
      label: "Network and budget",
      description: "Outbound permissions and spend limits.",
      settings: [BOOLEAN],
    },
    {
      id: "security",
      label: "Security",
      description: "Access control settings.",
      settings: [SECRET],
    },
  ],
  restart: {
    required: true,
    pending: ["LRP_API_ACCESS_KEY"],
    message: "Saved changes are waiting for a restart of the application.",
  },
  invalid: [],
  policy: "Values are validated before writing.",
  secrets_policy: "Secret values are never returned to the browser.",
};

describe("EnvironmentConfiguration page", () => {
  beforeEach(() => {
    apiMock.environment.overview.mockReset();
    apiMock.environment.overview.mockResolvedValue(OVERVIEW);
    apiMock.environment.validate.mockReset();
    apiMock.environment.update.mockReset();
    apiMock.environment.clear.mockReset();
  });

  it("renders groups, restart state and write-only secret inputs", async () => {
    render(<MemoryRouter><EnvironmentConfiguration /></MemoryRouter>);
    expect(await screen.findByText("Configuration status")).toBeTruthy();
    expect(screen.getByText("2 recognised settings")).toBeTruthy();
    expect(screen.getByText(/waiting for restart:/)).toBeTruthy();
    expect(screen.getAllByText("LRP_API_ACCESS_KEY").length).toBeGreaterThan(0);

    const secretInput = screen.getByLabelText(/new secret value/i) as HTMLInputElement;
    expect(secretInput.type).toBe("password");
    expect(secretInput.value).toBe("");
    expect(screen.getByText(/configured — value hidden/i)).toBeTruthy();
    const secretCard = secretInput.closest("article") as HTMLElement;
    expect(
      (within(secretCard).getByRole("button", { name: "save" }) as HTMLButtonElement).disabled,
    ).toBe(true);
  });

  it("validates a candidate value without writing it", async () => {
    const validated: EnvironmentValidateView = {
      status: "ok",
      valid: true,
      env_name: "LRP_ALLOW_PAID_APIS",
      secret: false,
      normalized: "true",
      errors: [],
      message: "Value is valid.",
    };
    apiMock.environment.validate.mockResolvedValue(validated);
    render(<MemoryRouter><EnvironmentConfiguration /></MemoryRouter>);
    await screen.findByText("Configuration status");

    const card = screen.getByText("Allow paid APIs").closest("article") as HTMLElement;
    fireEvent.change(within(card).getByLabelText("value"), { target: { value: "true" } });
    fireEvent.click(within(card).getByRole("button", { name: "validate" }));

    await waitFor(() => expect(apiMock.environment.validate).toHaveBeenCalledWith("LRP_ALLOW_PAID_APIS", "true"));
    expect(await within(card).findByRole("status")).toHaveProperty(
      "textContent",
      expect.stringContaining("Nothing was written."),
    );
    expect(apiMock.environment.update).not.toHaveBeenCalled();
  });

  it("reports a save honestly as restart-required", async () => {
    const saved: EnvironmentMutationView = {
      status: "ok",
      action: "update",
      saved: true,
      cleared: false,
      env_name: "LRP_ALLOW_PAID_APIS",
      setting: { ...BOOLEAN, configured: true, source: "dotenv", in_dotenv: true, status: "saved_restart_required", status_label: "Saved, restart required", value: true },
      restart_required: true,
      status_label: "Saved, restart required",
      message: "Saved; restart the application to apply it.",
    };
    apiMock.environment.update.mockResolvedValue(saved);
    render(<MemoryRouter><EnvironmentConfiguration /></MemoryRouter>);
    await screen.findByText("Configuration status");

    const card = screen.getByText("Allow paid APIs").closest("article") as HTMLElement;
    fireEvent.change(within(card).getByLabelText("value"), { target: { value: "true" } });
    fireEvent.click(within(card).getByRole("button", { name: "save" }));

    await waitFor(() => expect(apiMock.environment.update).toHaveBeenCalledWith("LRP_ALLOW_PAID_APIS", "true"));
    expect(await within(card).findByText(/restart the application to apply it/i)).toBeTruthy();
  });
});
