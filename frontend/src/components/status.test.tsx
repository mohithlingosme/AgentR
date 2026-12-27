import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { StatePill, VerificationPill, toneFor } from "@/components/ui";

describe("status vocabulary smoke", () => {
  it("renders blocked, waiting and unverified states without implying confirmation", () => {
    render(
      <div>
        <StatePill state="BLOCKED" />
        <StatePill state="WAITING_APPROVAL" />
        <StatePill state="PENDING" />
        <VerificationPill status="UNVERIFIED" />
      </div>,
    );
    expect(screen.getByText("blocked")).toBeTruthy();
    expect(screen.getByText("waiting approval")).toBeTruthy();
    expect(screen.getByText("pending")).toBeTruthy();
    expect(screen.getByText("unverified")).toBeTruthy();
  });

  it("keeps verification and blocking tones distinct", () => {
    expect(toneFor("BLOCKED")).toBe("bad");
    expect(toneFor("WAITING_APPROVAL")).toBe("warn");
    expect(toneFor("UNVERIFIED", "verification")).toBe("machine");
    expect(toneFor("VERIFIED", "verification")).toBe("ok");
  });
});
