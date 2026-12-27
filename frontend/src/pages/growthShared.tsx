/**
 * Small shared pieces for the growth-spine consoles: one POST helper, row extraction and a heading.
 * The consoles never compute a score, a rights decision or a date — they send the operator's input
 * and render whatever the backend returns, including its refusals.
 */
import { useCallback, useState } from "react";
import type { ReactNode } from "react";

import { getActor } from "@/api/client";
import { ErrorState } from "@/components/ui";

export function actorName(): string {
  return getActor().name || "";
}

export function rowsOf(payload: unknown, key: string): Record<string, unknown>[] {
  if (!payload || typeof payload !== "object") return [];
  const value = (payload as Record<string, unknown>)[key];
  return Array.isArray(value) ? (value as Record<string, unknown>[]) : [];
}

export function firstRows(payload: unknown, ...keys: string[]): Record<string, unknown>[] {
  for (const key of keys) {
    const rows = rowsOf(payload, key);
    if (rows.length) return rows;
  }
  return [];
}

export interface ActionState {
  busy: boolean;
  error: unknown;
  result: unknown;
  run: (fn: () => Promise<unknown>) => Promise<unknown>;
  reset: () => void;
}

export function useAction(): ActionState {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [result, setResult] = useState<unknown>(null);
  const run = useCallback(async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      const value = await fn();
      setResult(value);
      return value;
    } catch (exc) {
      setError(exc);
      setResult(null);
      return null;
    } finally {
      setBusy(false);
    }
  }, []);
  const reset = useCallback(() => {
    setError(null);
    setResult(null);
  }, []);
  return { busy, error, result, run, reset };
}

export function ActionFeedback({ action, max = 3200 }: { action: ActionState; max?: number }) {
  if (action.busy) {
    return (
      <p role="status" aria-live="polite" className="text-[12px] text-ink-faint">
        sending to the local backend…
      </p>
    );
  }
  if (action.error != null) return <ErrorState error={action.error} />;
  if (action.result == null) return null;
  return (
    <pre className="max-h-[280px] overflow-auto rounded-card border border-rule bg-paper-raised p-3 font-mono text-[11.5px] leading-relaxed text-ink-soft">
      {JSON.stringify(action.result, null, 2).slice(0, max)}
    </pre>
  );
}

export function PageHeading({
  eyebrow,
  title,
  lede,
  actions,
}: {
  eyebrow: string;
  title: string;
  lede: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <header className="page-rise flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <p className="eyebrow">{eyebrow}</p>
        <h1 className="page-title mt-1.5">{title}</h1>
        <p className="page-lede mt-2 max-w-[70ch]">{lede}</p>
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </header>
  );
}
