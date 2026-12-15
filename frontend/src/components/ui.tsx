/**
 * Shared primitives. Two rules shape them:
 *
 * * Colour carries verification meaning only — green is reserved for a state a named human
 *   confirmed, amber for machine-derived, oxblood for refused/blocked. Nothing decorative.
 * * A backend refusal is shown in full, with its `code` and `request_id`. The message explains
 *   which control blocked the action, and that explanation is the useful part of the answer.
 */
import type { ReactNode } from "react";
import { Link } from "react-router-dom";

import { ApiError } from "@/api/client";

export type Tone = "neutral" | "ok" | "warn" | "bad" | "info" | "machine";

const TONE_CLASSES: Record<Tone, string> = {
  neutral: "border-rule text-ink-soft bg-paper",
  ok: "border-verdigris/45 text-verdigris bg-verdigris/8",
  warn: "border-amber/50 text-amber bg-amber/10",
  bad: "border-oxblood/45 text-oxblood bg-oxblood/8",
  info: "border-slate/40 text-slate bg-slate/8",
  machine: "border-rule text-ink-faint bg-paper/70",
};

const VERIFICATION_TONE: Record<string, Tone> = {
  VERIFIED: "ok",
  PARTIALLY_VERIFIED: "warn",
  UNVERIFIED: "machine",
  DISPUTED: "bad",
  NOT_APPLICABLE: "neutral",
};

const STATE_TONE: Record<string, Tone> = {
  APPROVED: "ok",
  REJECTED: "bad",
  PENDING: "warn",
  DEFERRED: "neutral",
  COMPLETED: "ok",
  RUNNING: "info",
  FAILED: "bad",
  BLOCKED: "bad",
  SKIPPED: "neutral",
  BUDGET_HALTED: "bad",
  WAITING_APPROVAL: "warn",
  OPEN: "warn",
  ACCEPTED: "ok",
  PROPOSED: "machine",
  RESEARCHED: "ok",
  OUTDATED: "neutral",
};

export function toneFor(value: string | null | undefined, kind: "verification" | "state" = "state"): Tone {
  const key = String(value ?? "").trim().toUpperCase();
  const table = kind === "verification" ? VERIFICATION_TONE : STATE_TONE;
  return table[key] ?? (kind === "verification" ? "machine" : "neutral");
}

export function Pill({ children, tone = "neutral", title }: { children: ReactNode; tone?: Tone; title?: string }) {
  return (
    <span
      title={title}
      className={`inline-flex items-center gap-1.5 rounded-[3px] border px-2 py-[2px] text-[10.5px] font-semibold tracking-[0.05em] whitespace-nowrap ${TONE_CLASSES[tone]}`}
    >
      {children}
    </span>
  );
}

export function VerificationPill({ status, title }: { status?: string | null; title?: string }) {
  const label = String(status || "UNVERIFIED").replace(/_/g, " ").toLowerCase();
  const tone = toneFor(status, "verification");
  return (
    <Pill
      tone={tone}
      title={
        title ??
        (tone === "ok"
          ? "a named human confirmed this against the source"
          : tone === "warn"
            ? "part of this was confirmed; the rest is still machine-derived"
            : "nothing here has been checked by a person yet")
      }
    >
      {tone === "ok" ? "verified" : tone === "warn" ? "partly verified" : label}
    </Pill>
  );
}

export function StatePill({ state, label }: { state?: string | null; label?: string }) {
  return <Pill tone={toneFor(state)}>{label ?? String(state || "—").replace(/_/g, " ").toLowerCase()}</Pill>;
}

export function Panel({
  title,
  subtitle,
  actions,
  children,
  className = "",
}: {
  title?: ReactNode;
  subtitle?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section className={`surface min-w-0 p-5 ${className}`}>
      {(title || actions) && (
        <header className="mb-4 flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
          <div className="min-w-0">
            {title && <h2 className="text-[17px] leading-tight">{title}</h2>}
            {subtitle && <p className="mt-1 max-w-[78ch] text-[12.5px] leading-relaxed text-ink-soft">{subtitle}</p>}
          </div>
          {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
        </header>
      )}
      {children}
    </section>
  );
}

export function Metric({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return (
    <div className="surface px-4 py-3.5" title={hint}>
      <div className="label-caps">{label}</div>
      <div className="mt-1 font-display text-[27px] leading-none tabular-nums">{value}</div>
      {hint && <div className="mt-1.5 text-[11.5px] leading-snug text-ink-faint">{hint}</div>}
    </div>
  );
}

export interface Column<T> {
  key: string;
  label: string;
  render: (row: T, index: number) => ReactNode;
  align?: "left" | "right";
  width?: string;
}

export function DataTable<T>({
  columns,
  rows,
  rowKey,
  empty = "nothing recorded yet",
  dense = false,
  onRowClick,
  isSelected,
}: {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T, index: number) => string;
  empty?: string;
  dense?: boolean;
  onRowClick?: (row: T) => void;
  isSelected?: (row: T) => boolean;
}) {
  if (!rows.length) return <EmptyState>{empty}</EmptyState>;
  const interactive = Boolean(onRowClick);
  return (
    <div
      className="overflow-x-auto"
      tabIndex={0}
      role="group"
      aria-label="Scrollable data table"
    >
      <table className="w-full border-collapse text-[13px]" style={{ minWidth: Math.min(columns.length * 112, 720) }}>
        <thead>
          <tr className="border-b border-rule text-left">
            {columns.map((column) => (
              <th
                key={column.key}
                scope="col"
                style={column.width ? { width: column.width } : undefined}
                className={`label-caps py-2 ${column.align === "right" ? "text-right" : ""}`}
              >
                {column.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr
              key={rowKey(row, index)}
              tabIndex={interactive ? 0 : undefined}
              onClick={onRowClick ? () => onRowClick(row) : undefined}
              onKeyDown={
                onRowClick
                  ? (event) => {
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        onRowClick(row);
                      }
                    }
                  : undefined
              }
              className={`border-b border-rule/60 align-top transition-colors last:border-0 ${
                interactive ? "cursor-pointer hover:bg-paper-sunken/60" : ""
              } ${isSelected?.(row) ? "bg-paper-sunken/80" : ""}`}
            >
              {columns.map((column) => (
                <td
                  key={column.key}
                  className={`${dense ? "py-1.5" : "py-2.5"} ${column.align === "right" ? "text-right tabular-nums" : ""}`}
                >
                  {column.render(row, index)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function KeyValue({ entries }: { entries: [string, ReactNode][] }) {
  const shown = entries.filter(([, value]) => value !== undefined && value !== null && value !== "");
  if (!shown.length) return <p className="text-[13px] text-ink-faint">no fields recorded</p>;
  return (
    <dl className="grid grid-cols-1 gap-x-5 gap-y-2 sm:grid-cols-2">
      {shown.map(([label, value]) => (
        <div key={label}>
          <dt className="label-caps">{label}</dt>
          <dd className="mt-0.5 text-[13.5px] break-words">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

const DOT_CLASSES: Record<Tone, string> = {
  neutral: "bg-ink-faint",
  ok: "bg-verdigris",
  warn: "bg-amber",
  bad: "bg-oxblood",
  info: "bg-slate",
  machine: "bg-ink-faint",
};

/** The backend's own `note`/`guarantee`/`rationale` strings, shown rather than paraphrased. */
export function Assurance({ items, tone = "info" }: { items: (string | null | undefined)[]; tone?: Tone }) {
  const lines = items.filter((v): v is string => Boolean(v && String(v).trim()));
  if (!lines.length) return null;
  return (
    <ul className="mt-3 space-y-1.5">
      {lines.map((line) => (
        <li key={line.slice(0, 40)} className="flex gap-2 text-[12px] text-ink-soft">
          <span aria-hidden className={`mt-[7px] h-1 w-1 shrink-0 rounded-full ${DOT_CLASSES[tone]}`} />
          <span>{line}</span>
        </li>
      ))}
    </ul>
  );
}

export function ErrorState({ error, retry }: { error: unknown; retry?: () => void }) {
  const apiError = error instanceof ApiError ? error : null;
  return (
    <div role="alert" className="surface border-oxblood/40 bg-oxblood/5 p-3.5 text-[13px]">
      <div className="flex items-center gap-2">
        <Pill tone="bad">{apiError ? `HTTP ${apiError.status}` : "error"}</Pill>
        {apiError?.code && <code className="text-oxblood">{apiError.code}</code>}
      </div>
      <p className="mt-2 text-ink">{apiError?.message || String(error)}</p>
      {apiError?.requestId && (
        <p className="mt-1.5 text-[11.5px] text-ink-faint">
          request id <code>{apiError.requestId}</code> — quote it if you check the audit log
        </p>
      )}
      {apiError && renderRefusalGuidance(apiError.details)}
      {retry && (
        <button
          type="button"
          className="mt-2.5 rounded-control border border-oxblood/40 px-2.5 py-1 text-[12.5px] text-oxblood hover:bg-oxblood/10"
          onClick={retry}
        >
          try again
        </button>
      )}
    </div>
  );
}

/**
 * The parts of a refusal that tell the researcher what to do instead. A gate refusal that lists the
 * human steps, or a verdict refusal that names the indexes still unrecorded, is more useful than the
 * status code, and it is the backend's own wording.
 */
function renderRefusalGuidance(details: Record<string, unknown>) {
  const steps = Array.isArray(details.human_steps) ? (details.human_steps as unknown[]) : [];
  const allowed = Array.isArray(details.allowed) ? (details.allowed as unknown[]) : [];
  const stillOpen = Array.isArray(details.still_open) ? (details.still_open as unknown[]) : [];
  const machineMayNot = Array.isArray(details.machine_may_not_set)
    ? (details.machine_may_not_set as unknown[])
    : [];
  const routes = ["record_verdict_via", "record_your_own_submission"]
    .map((key) => (typeof details[key] === "string" ? String(details[key]) : ""))
    .filter(Boolean);
  const extraNote = typeof details.note === "string" ? details.note : "";
  if (!steps.length && !allowed.length && !stillOpen.length && !machineMayNot.length && !routes.length && !extraNote) {
    return null;
  }
  return (
    <div className="mt-2 space-y-1.5 border-t border-rule pt-2 text-[12px]">
      {steps.length ? (
        <div>
          <span className="label-caps">what a person does instead</span>
          <ol className="list-decimal pl-5 text-ink-soft">
            {steps.map((step) => <li key={String(step).slice(0, 40)}>{String(step)}</li>)}
          </ol>
        </div>
      ) : null}
      {stillOpen.length ? (
        <p className="text-amber">still unrecorded: {stillOpen.map(String).join(", ")}</p>
      ) : null}
      {allowed.length ? <p className="text-ink-faint">accepted values: {allowed.map(String).join(" · ")}</p> : null}
      {machineMayNot.length ? (
        <p className="text-ink-faint">a machine may never set: {machineMayNot.map(String).join(" · ")}</p>
      ) : null}
      {routes.map((route) => (
        <p key={route} className="text-ink-faint">
          the route that does: <code className="text-[11.5px]">{route}</code>
        </p>
      ))}
      {extraNote && <p className="text-ink-soft">{extraNote}</p>}
    </div>
  );
}

/**
 * A table derived from whatever keys the endpoint returned.
 *
 * Used where a payload is genuinely free-form (an agent's output, a run summary). It renders the
 * backend's own field names rather than a label the UI invents, which is the honest option when there
 * is no contract to name.
 */
export function AutoTable({
  rows,
  maxColumns = 7,
  empty = "no rows",
}: {
  rows: Record<string, unknown>[];
  maxColumns?: number;
  empty?: string;
}) {
  if (!rows.length) return <EmptyState>{empty}</EmptyState>;
  const keys: string[] = [];
  for (const row of rows) {
    for (const key of Object.keys(row)) if (!keys.includes(key)) keys.push(key);
  }
  const shown = keys.slice(0, maxColumns);
  return (
    <DataTable
      rows={rows}
      dense
      rowKey={(row, index) => String(row.code ?? row.id ?? index)}
      columns={shown.map((key) => ({
        key,
        label: key,
        render: (row: Record<string, unknown>) => renderCell(row[key]),
      }))}
    />
  );
}

function renderCell(value: unknown): ReactNode {
  if (value === null || value === undefined || value === "") return <span className="text-ink-faint">—</span>;
  if (typeof value === "boolean") return <Pill tone={value ? "ok" : "machine"}>{value ? "yes" : "no"}</Pill>;
  if (typeof value === "number") return <span className="tabular-nums">{value.toLocaleString("en-IN")}</span>;
  if (Array.isArray(value)) return <span className="text-[12px]">{value.map((v) => String(v)).join(", ")}</span>;
  if (typeof value === "object") return <code className="text-[11.5px] text-ink-faint">{JSON.stringify(value).slice(0, 120)}</code>;
  const text = String(value);
  if (/^(PENDING|APPROVED|REJECTED|COMPLETED|FAILED|BLOCKED|UNVERIFIED|VERIFIED|PARTIALLY_VERIFIED|DISPUTED|RUNNING|SKIPPED|OPEN|PROPOSED|ACCEPTED)$/.test(text)) {
    return <StatePill state={text} />;
  }
  return <span title={text.length > 160 ? text : undefined}>{text.slice(0, 160)}</span>;
}

export function Loading({ label = "reading from the local backend…" }: { label?: string }) {
  return (
    <p role="status" aria-live="polite" className="flex items-center gap-2 text-[12.5px] text-ink-faint">
      <span aria-hidden className="inline-block h-2 w-2 animate-pulse rounded-full bg-ink-faint" />
      {label}
    </p>
  );
}

export function EmptyState({ children }: { children: ReactNode }) {
  return (
    <p className="rounded-card border border-dashed border-rule bg-paper/40 px-4 py-5 text-center text-[13px] text-ink-faint">
      {children}
    </p>
  );
}

const BUTTON_TONES = {
  primary: "border-navy bg-navy text-paper hover:bg-navy/90",
  danger: "border-oxblood/50 text-oxblood hover:bg-oxblood/8",
  neutral: "border-rule bg-paper-raised text-ink-soft hover:border-ink-faint hover:text-ink",
} as const;

export function Button({
  children,
  onClick,
  disabled,
  tone = "neutral",
  type = "button",
  title,
}: {
  children: ReactNode;
  onClick?: () => void;
  disabled?: boolean;
  tone?: "neutral" | "primary" | "danger";
  type?: "button" | "submit";
  title?: string;
}) {
  return (
    <button
      type={type}
      title={title}
      onClick={onClick}
      disabled={disabled}
      className={`inline-flex min-h-[32px] items-center justify-center whitespace-nowrap rounded-control border px-3 py-1 text-[12.5px] font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-45 ${BUTTON_TONES[tone]}`}
    >
      {children}
    </button>
  );
}

/**
 * The same control as a route change. A `<button>` nested in an `<a>` is not focusable as one thing,
 * so navigation keeps the link element and borrows the styling instead.
 */
export function LinkButton({
  to,
  children,
  tone = "neutral",
  title,
}: {
  to: string;
  children: ReactNode;
  tone?: "neutral" | "primary" | "danger";
  title?: string;
}) {
  return (
    <Link
      to={to}
      title={title}
      className={`inline-flex min-h-[32px] items-center justify-center whitespace-nowrap rounded-control border px-3 py-1 text-[12.5px] font-medium transition-colors ${BUTTON_TONES[tone]}`}
    >
      {children}
    </Link>
  );
}

export function TextField({
  label,
  value,
  onChange,
  placeholder,
  type = "text",
  hint,
}: {
  label: string;
  value: string;
  onChange: (next: string) => void;
  placeholder?: string;
  type?: string;
  hint?: string;
}) {
  return (
    <label className="block text-[12.5px]">
      <span className="label-caps">{label}</span>
      <input
        type={type}
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        className="mt-1 w-full rounded-control border border-rule bg-paper-raised px-2.5 py-1.5 text-[13px] text-ink hover:border-ink-faint"
      />
      {hint && <span className="mt-1 block text-[11.5px] text-ink-faint">{hint}</span>}
    </label>
  );
}

export function TextArea({
  label,
  value,
  onChange,
  rows = 3,
  placeholder,
}: {
  label: string;
  value: string;
  onChange: (next: string) => void;
  rows?: number;
  placeholder?: string;
}) {
  return (
    <label className="block text-[12.5px]">
      <span className="label-caps">{label}</span>
      <textarea
        rows={rows}
        value={value}
        placeholder={placeholder}
        onChange={(event) => onChange(event.target.value)}
        className="mt-1 w-full rounded-control border border-rule bg-paper-raised px-2.5 py-1.5 font-mono text-[12.5px] text-ink hover:border-ink-faint"
      />
    </label>
  );
}

export function Prose({ text, className = "" }: { text: string; className?: string }) {
  return <div className={`text-[13.5px] whitespace-pre-wrap ${className}`}>{text}</div>;
}

export function formatNumber(value: unknown): string {
  const num = Number(value);
  return Number.isFinite(num) ? num.toLocaleString("en-IN") : String(value ?? "—");
}

export function formatMoney(value: unknown): string {
  const num = Number(value);
  return Number.isFinite(num) ? `₹${num.toLocaleString("en-IN", { maximumFractionDigits: 2 })}` : "—";
}

/**
 * Render a backend timestamp.
 *
 * Every stored time in this platform is UTC, but a SQLite `DATETIME` column drops the offset on the
 * way out, so most routes hand back an unmarked string. Left alone, `Date` reads that as *local* time
 * and every table in the workbench shifts by the operator's offset. A bare ISO date-time is therefore
 * treated as UTC here; one that already carries `Z` or `±hh:mm` is left exactly as written.
 */
export function formatTime(value: string | null | undefined): string {
  if (!value) return "—";
  const bare = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2})?(\.\d+)?$/.test(value.trim());
  const date = new Date(bare ? `${value.trim().replace(" ", "T")}Z` : value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString("en-GB", { hour12: false });
}
