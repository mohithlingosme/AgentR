/**
 * One button, one POST, one honest result.
 *
 * Mutating calls in this product mostly come back with a `note`, a `status` and sometimes a refusal.
 * `ActionButton` keeps that response visible next to the control that produced it, so a researcher can
 * see *why* something was blocked instead of watching a spinner and guessing.
 */
import { useState } from "react";
import type { ReactNode } from "react";

import { ApiError, getActor } from "@/api/client";
import type { Envelope } from "@/api/types";
import { Button, ErrorState, Pill } from "@/components/ui";

export interface ActionResult {
  status?: string;
  note?: string;
  message?: string;
  guarantee?: string;
  [key: string]: unknown;
}

export function ResultNote({ result }: { result: (Envelope & ActionResult) | null }) {
  if (!result) return null;
  const status = String(result.status ?? "");
  const tone = status === "ok" || status === "LLM_ENRICHED" ? "ok" : status === "refused" ? "bad" : "info";
  const extras = [result.note, result.message, result.guarantee].filter(Boolean) as string[];
  return (
    <div className="mt-2 text-[12px]" role="status" aria-live="polite">
      <Pill tone={tone}>{status || "done"}</Pill>
      {extras.map((line) => (
        <p key={line.slice(0, 40)} className="mt-1 text-ink-soft">
          {line}
        </p>
      ))}
    </div>
  );
}

export function ActionButton({
  label,
  run,
  onDone,
  humanOnly,
  tone = "neutral",
  title,
  disabled,
  confirm,
  children,
}: {
  label: string;
  run: () => Promise<unknown>;
  onDone?: () => void;
  /**
   * Marks a route the backend signs with a person. With no operator name set the control is inert:
   * the request would be refused with `human_actor_required` anyway, and a button that looks pressable
   * but is not is worse than one that plainly says it is waiting for a name.
   */
  humanOnly?: boolean;
  tone?: "neutral" | "primary" | "danger";
  title?: string;
  disabled?: boolean;
  /**
   * When set, the button asks for this exact word before firing: the first click arms it, the second
   * performs it. Arming is a click, so it must never be what disables the control — a button disabled
   * until it has been clicked cannot be clicked.
   */
  confirm?: string;
  children?: (result: (Envelope & ActionResult) | null) => ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const [result, setResult] = useState<(Envelope & ActionResult) | null>(null);
  const [armed, setArmed] = useState(false);

  const unnamed = humanOnly && !getActor().name;

  async function fire() {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const value = (await run()) as Envelope & ActionResult;
      setResult(value ?? { status: "ok" });
      onDone?.();
    } catch (exc) {
      setError(exc instanceof ApiError ? exc : new ApiError(0, null, String(exc)));
    } finally {
      setBusy(false);
      setArmed(false);
    }
  }

  return (
    <span className="inline-block">
      <Button
        tone={tone}
        disabled={disabled || busy || (humanOnly && !getActor().name)}
        title={unnamed ? "this action is refused unless an operator name is set in the header" : title}
        onClick={() => (confirm && !armed ? setArmed(true) : fire())}
      >
        {busy ? "working…" : confirm && !armed ? `click to confirm "${confirm}"` : label}
      </Button>
      {unnamed && !busy && (
        <span className="ml-2 text-[11.5px] text-oxblood">needs a named human actor</span>
      )}
      {error && <div className="mt-2"><ErrorState error={error} /></div>}
      {children ? children(result) : <ResultNote result={result} />}
    </span>
  );
}
