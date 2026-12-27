/**
 * The application chrome: who signs, what this machine can actually do, and where you are.
 *
 * Three regions, each with a job the tabs cannot do for it. The header carries the operator identity,
 * because every decision on this platform is attributed and a gate approved by nobody is the failure
 * the product guarantees is impossible. The status strip carries the switches — backend, database,
 * local runtime, providers, paid-API allowance, project money, waiting gates — because a run taken
 * while the wrong switch was on is only discoverable afterwards unless it is visible beforehand.
 * The sidebar carries the twelve research sections plus the platform ones, and stays put while the
 * content changes, so a researcher can tell where they are without reading the URL.
 *
 * Nothing here invents a state. Each pill is a field from one of the chrome reads, and a read that
 * failed is shown as unknown rather than as the optimistic end of its range. In particular, the
 * providers pill counts what is *switched on*, never what is *connected*: no endpoint in this build
 * proves a live connection to a source, so the UI never claims one. Credential values are not
 * rendered at all — the backend already masks them, and the strip only says whether a key is held.
 */
import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";

import { actorKindLabel, getActor, hasApiKey, setActor, setApiKey } from "@/api/client";
import type { ActorKind } from "@/api/client";
import type { Tone } from "@/components/ui";
import { Button, ErrorState, Pill, TextField } from "@/components/ui";
import { loadChrome, useChrome } from "@/hooks/useChrome";
import type { ChromeState } from "@/hooks/useChrome";
import { NAV_GROUPS, PLATFORM_NAV, activeKey, projectNav } from "@/navigation";
import type { NavItem } from "@/navigation";

interface Fact {
  label: string;
  value: string;
  tone: Tone;
  title: string;
}

/** `/projects/new` and `/projects/sample` are pages, not a project code. */
function projectIdent(pathname: string): string {
  const match = /^\/projects\/([^/]+)/.exec(pathname);
  const ident = match?.[1] ?? "";
  return ident && ident !== "new" && ident !== "sample" ? ident : "";
}

function statusFacts(chrome: ChromeState): Fact[] {
  const { health, settings, model, providers, approvals } = chrome;
  const overview = chrome.project;
  const row = overview?.project ?? null;
  const network = settings?.network;
  const security = settings?.security;
  const database = health?.database;
  const offline = Boolean(health?.offline_mode ?? network?.offline_mode);
  const paid = Boolean(network?.allow_paid_apis);
  const facts: Fact[] = [];

  facts.push({
    label: "backend",
    value: health ? "up" : chrome.loading ? "reading…" : "down",
    tone: health ? "ok" : chrome.loading ? "neutral" : "bad",
    title: health
      ? `${health.service} ${health.version} on this machine`
      : chrome.error?.message || "the FastAPI service on this machine is not answering",
  });

  facts.push({
    label: "database",
    value: database ? (database.reachable ? "readable" : "unreachable") : "unknown",
    tone: database ? (database.reachable ? "ok" : "bad") : "neutral",
    title: [
      database?.dialect || "sqlite file on this machine",
      database?.error,
      health ? `${health.counts.projects} project(s), ${health.counts.pending_approvals} gate(s) pending` : null,
      health && !health.fts.available ? `full-text search unavailable: ${health.fts.fallback}` : null,
    ]
      .filter(Boolean)
      .join(" — "),
  });

  const llm = settings?.text_to_llm;
  const modelName = model?.configured.model || llm?.model || "";
  const backendName = model?.configured.backend || llm?.backend || "none";
  facts.push({
    label: "local AI",
    value: model
      ? model.status === "reachable"
        ? model.inference_possible ? "ready" : "no model"
        : model.status === "model_missing"
          ? "model absent"
          : model.status === "unreachable"
            ? "not running"
            : "not tested"
      : chrome.loading
        ? "reading…"
        : "unknown",
    tone: model
      ? model.status === "reachable"
        ? model.inference_possible
          ? "ok"
          : "warn"
        : model.status === "model_missing"
          ? "warn"
          : model.status === "unreachable"
            ? "bad"
            : "neutral"
      : "neutral",
    title: [
      `${backendName}${modelName ? ` · ${modelName}` : ""}`,
      model?.configured.reason || model?.fix,
      model?.listing.error,
      model?.note,
      "read from the runtime's own model list; a hosted endpoint is never probed from the browser path",
    ]
      .filter(Boolean)
      .join(" — "),
  });

  facts.push({
    label: "providers",
    value: providers ? `${providers.enabled.length}/${providers.providers.length} on` : "unknown",
    tone: providers?.enabled.length ? "info" : "neutral",
    title: [
      "source adapters that this build can call, not adapters proven reachable right now",
      providers ? `paid calls ${providers.paid_apis_allowed ? "allowed" : "refused"}` : null,
      providers?.assertion,
    ]
      .filter(Boolean)
      .join(" — "),
  });

  facts.push({
    label: "offline",
    value: offline ? "on" : "off",
    tone: offline ? "info" : "neutral",
    title: "LRP_OFFLINE_MODE blocks every network call, including the free lookups",
  });

  facts.push({
    label: "paid APIs",
    value: paid ? "allowed" : "blocked",
    tone: paid ? "warn" : "ok",
    title: "LRP_ALLOW_PAID_APIS — while this is off, a chargeable call is refused, and each one still needs a human approval",
  });

  if (row) {
    const budget = overview?.budget;
    const spent = budget?.spent_inr ?? row.budget_spent_inr;
    const ceiling = budget?.budget_max_inr ?? row.budget_max_inr;
    const remaining = budget?.remaining_inr ?? row.budget_remaining_inr;
    const near = Number(spent) >= Number(ceiling) * 0.9;
    facts.push({
      label: `${row.code} spent`,
      value: `₹${spent} of ₹${ceiling}`,
      tone: near ? "bad" : "ok",
      title: `${budget?.warning ? "the budget warning is on; " : ""}₹${remaining} left under this project's ceiling; declared or observed expenditure only, nothing here was charged by a machine`,
    });
  }

  const gates = overview?.pending_approval_count ?? approvals?.count ?? 0;
  facts.push({
    label: "gates waiting",
    value: String(gates),
    tone: gates ? "warn" : "ok",
    title: `${approvals?.decidable_by || "a named human only"} — approving records a decision, it never performs the gated act`,
  });

  const needsKey = Boolean(security?.api_require_key);
  facts.push({
    label: "api key",
    value: needsKey ? (hasApiKey() ? "held" : "required") : "not needed",
    tone: needsKey && !hasApiKey() ? "bad" : "neutral",
    title: "LRP_API_REQUIRE_KEY gates this deployment; the key is held in memory for this page session only and is never displayed",
  });

  return facts;
}

function NavList({
  items,
  active,
  badgeFor,
  onNavigate,
}: {
  items: NavItem[];
  active: string;
  badgeFor?: (key: string) => number;
  onNavigate?: () => void;
}) {
  return (
    <ul className="space-y-0.5">
      {items.map((item) => {
        const on = item.key === active;
        const badge = badgeFor?.(item.key) ?? 0;
        return (
          <li key={item.key}>
            <Link
              to={item.to}
              onClick={onNavigate}
              aria-current={on ? "page" : undefined}
              title={item.hint}
              className={`flex min-h-[34px] items-center rounded-r-control border-l-2 py-1.5 pl-3 pr-2 text-[13px] leading-snug transition-colors ${
                on
                  ? "border-l-navy bg-paper-sunken/80 font-medium text-ink"
                  : "border-l-transparent text-ink-soft hover:bg-paper-sunken/60 hover:text-ink"
              }`}
            >
              <span className="flex min-w-0 flex-1 items-center justify-between gap-2">
                <span className="truncate">{item.label}</span>
                {badge > 0 && <Pill tone="warn">{badge}</Pill>}
              </span>
            </Link>
            {on && <p className="mb-1 mt-1 pl-3 pr-2 text-[11px] leading-snug text-ink-faint">{item.hint}</p>}
          </li>
        );
      })}
    </ul>
  );
}

function ActorControls() {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState(getActor().name);
  const [kind, setKind] = useState<ActorKind>(getActor().kind);
  const [key, setKey] = useState("");
  const wrapRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);

  useEffect(() => setName(getActor().name), [open]);

  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    const onPointer = (event: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    document.addEventListener("mousedown", onPointer);
    return () => {
      document.removeEventListener("keydown", onKey);
      document.removeEventListener("mousedown", onPointer);
    };
  }, [open]);

  const current = getActor();
  return (
    <div ref={wrapRef} className="relative">
      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-haspopup="dialog"
        aria-controls="actor-panel"
        className="flex min-h-[32px] items-center gap-2 rounded-control border border-rule bg-paper-raised px-2.5 py-1 text-[12.5px] hover:border-ink-faint"
        title="Who signs the decisions made from this browser"
      >
        <span className="label-caps">actor</span>
        <span className={current.name ? "text-ink" : "font-medium text-oxblood"}>{current.name || "unnamed"}</span>
        <Pill tone={current.kind === "USER" ? "ok" : "machine"}>{actorKindLabel(current.kind)}</Pill>
      </button>

      {open && (
        <div
          id="actor-panel"
          role="dialog"
          aria-label="Operator identity"
          className="surface absolute right-0 z-30 mt-2 w-[min(22rem,calc(100vw-1.5rem))] p-4 shadow-pop"
        >
          <h2 className="text-[15px]">Operator identity</h2>
          <p className="mt-1 text-[12px] leading-relaxed text-ink-soft">
            Human-only actions — approving a gate, marking a claim verified, promoting a topic,
            deleting a project — are refused with <code>403</code> unless this names a person. A
            machine actor cannot sign.
          </p>
          <div className="mt-3 space-y-2">
            <TextField label="name" value={name} onChange={setName} placeholder="e.g. Mohit" />
            <div className="flex gap-2">
              {(["USER", "AGENT", "SYSTEM"] as ActorKind[]).map((option) => (
                <button
                  key={option}
                  type="button"
                  aria-pressed={kind === option}
                  onClick={() => setKind(option)}
                  className={`min-h-[30px] rounded-control border px-2.5 py-1 text-[12px] ${
                    kind === option ? "border-slate bg-slate/12 text-slate" : "border-rule text-ink-faint hover:text-ink"
                  }`}
                >
                  {actorKindLabel(option)}
                </button>
              ))}
            </div>
            {!current.name && (
              <p className="text-[11.5px] text-oxblood">No operator is named; gated actions stay disabled.</p>
            )}
            <Button
              tone="primary"
              onClick={() => {
                setActor(name, kind);
                setOpen(false);
              }}
            >
              save
            </Button>
          </div>
          <div className="mt-4 border-t border-rule pt-3">
            <TextField
              label="API key (memory only)"
              type="password"
              value={key}
              onChange={(next) => {
                setKey(next);
                setApiKey(next);
              }}
              placeholder={hasApiKey() ? "a key is held for this page session" : "only if LRP_API_REQUIRE_KEY is set"}
              hint="Never written to disk, localStorage or the audit log. Reloading forgets it."
            />
          </div>
          <div className="mt-4 border-t border-rule pt-3">
            <Link to="/platform" className="text-[12.5px] text-verdigris underline decoration-rule">
              platform settings
            </Link>
          </div>
        </div>
      )}
    </div>
  );
}

export function Layout({ children }: { children: ReactNode }) {
  const location = useLocation();
  const chrome = useChrome();
  const ident = projectIdent(location.pathname);

  useEffect(() => {
    loadChrome(ident);
  }, [ident]);

  const project = chrome.project?.project ?? null;
  const slug = location.pathname.split("/").filter(Boolean).pop() ?? "";
  const research = ident ? projectNav(ident) : [];
  const activeResearch = ident ? activeKey(research, location.pathname, slug) : "";
  const activePlatform = activeKey(PLATFORM_NAV, location.pathname, "");
  const facts = statusFacts(chrome);
  const waiting = chrome.project?.pending_approval_count ?? chrome.approvals?.count ?? 0;
  const badges: Record<string, number> = { approvals: waiting };

  const sidebar = (onNavigate?: () => void) => (
    <>
      {NAV_GROUPS.map((group) => (
        <div key={group.key} className="mb-3" data-nav-group={group.key}>
          <div className="label-caps mb-1 px-3" title={group.hint}>{group.label}</div>
          <NavList items={group.items} active={activePlatform} badgeFor={(key) => badges[key as keyof typeof badges] ?? 0} onNavigate={onNavigate} />
        </div>
      ))}
      {research.length > 0 && (
        <div className="mt-5 border-t border-rule pt-3">
          <div className="label-caps mb-1 px-3">Research in {project?.code ?? ident}</div>
          <NavList items={research} active={activeResearch} onNavigate={onNavigate} />
        </div>
      )}
    </>
  );

  return (
    <div className="flex min-h-screen flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded-control focus:bg-ink focus:px-3 focus:py-1.5 focus:text-[12.5px] focus:text-paper">
        skip to content
      </a>

      <header className="sticky top-0 z-20 border-b border-rule bg-paper/95 backdrop-blur">
        <div className="mx-auto flex max-w-[1360px] flex-wrap items-center gap-x-5 gap-y-2 px-5 py-2.5">
          <Link to="/" className="flex items-center gap-2.5" title="LexResearch AI — workspace home">
            <img src="/app-icon.png" alt="" width={34} height={34} className="h-[34px] w-[34px] rounded-[7px] shadow-card" />
            <span className="flex flex-col leading-none">
              <span className="font-display text-[19px] tracking-tight">LexResearch AI</span>
              <span className="mt-1 hidden text-[9.5px] uppercase tracking-[0.17em] text-ink-faint sm:block">
                local-first legal research
              </span>
            </span>
          </Link>
          {project && (
            <Link
              to={`/projects/${project.code}/overview`}
              className="flex min-w-0 items-center gap-2 border-l border-rule pl-4 text-[12.5px]"
              title={project.title}
            >
              <span className="max-w-[42ch] truncate text-ink">{project.title}</span>
              <code className="hidden text-ink-faint sm:inline">{project.code}</code>
              {project.is_sample_data && <Pill tone="warn" title="written by the labelled sample seeder, not by live research">sample</Pill>}
            </Link>
          )}
          <div className="ml-auto flex items-center gap-3">
            <Link
              to="/approvals"
              aria-label={`${waiting} gate${waiting === 1 ? "" : "s"} waiting on a named human`}
              className="relative flex min-h-[32px] items-center rounded-control border border-rule bg-paper-raised px-2.5 py-1 text-[12px] text-ink-soft hover:border-ink-faint hover:text-ink"
              title="gates waiting on a named human"
            >
              <span className="label-caps">gates</span>
              <span className={`ml-2 text-[13px] font-semibold tabular-nums ${waiting ? "text-oxblood" : "text-ink-faint"}`}>{waiting}</span>
            </Link>
            <a href="/docs" target="_blank" rel="noreferrer" className="hidden text-[12.5px] text-ink-soft hover:text-ink lg:inline" title="the OpenAPI surface of the same backend">
              API docs
            </a>
            <ActorControls />
          </div>
        </div>

        <div className="border-t border-rule/70 bg-paper-raised/60">
          {/* A scrolling row below `md`: nine wrapped status lines would make the sticky header taller
              than the screen, and the content underneath it becomes unclickable. */}
          <div
            aria-label="System status"
            className="mx-auto flex max-w-[1360px] items-center gap-1.5 overflow-x-auto px-5 py-1.5 [&>*]:shrink-0 md:flex-wrap"
          >
            {facts.map((fact) => (
              <Pill key={fact.label} tone={fact.tone} title={fact.title}>
                <span className="text-ink-faint">{fact.label}</span> {fact.value}
              </Pill>
            ))}
            <span className="label-caps ml-auto tabular-nums" title="when the chrome last read the backend">
              {chrome.stamp ? new Date(chrome.stamp).toLocaleTimeString("en-GB", { hour12: false }) : "—"}
            </span>
          </div>
        </div>
      </header>

      {project?.is_sample_data && (
        <div className="border-b border-amber/45 bg-amber/10">
          <p className="mx-auto max-w-[1360px] px-5 py-1.5 text-[12px] text-ink">
            <Pill tone="warn">sample project</Pill>{" "}
            <span className="ml-1">
              These records were written by the labelled demo seeder so the workflow can be walked end
              to end. They are illustrative, not live research: none is verified, no citation in them
              was checked against a source, and nothing here may be quoted as a legal proposition.
            </span>
          </p>
        </div>
      )}

      <div className="mx-auto flex w-full max-w-[1360px] flex-1 gap-6 px-5">
        <aside className="hidden w-[232px] shrink-0 py-5 lg:block">
          <div className="sticky top-[94px] max-h-[calc(100vh-118px)] overflow-y-auto pr-1">{sidebar()}</div>
        </aside>
        <main id="main" className="min-w-0 flex-1 py-5">
          <details className="surface mb-4 p-2 lg:hidden">
            <summary className="flex cursor-pointer list-none items-center justify-between rounded-control px-2 py-1.5 text-[13px] font-medium marker:hidden">
              <span>Sections</span>
              <span aria-hidden className="text-ink-faint">⌄</span>
            </summary>
            <div className="mt-2 border-t border-rule pt-3">{sidebar()}</div>
          </details>
          {chrome.error && !chrome.health && (
            <div className="mb-4">
              <ErrorState error={chrome.error} retry={() => loadChrome(ident)} />
            </div>
          )}
          {children}
        </main>
      </div>

      <footer className="mt-6 border-t border-rule py-5">
        <p className="mx-auto max-w-[1360px] px-5 text-[11.5px] leading-relaxed text-ink-faint">
          Nothing leaves this machine unless a switch allows it and a person asked. No manuscript is
          submitted, no fee is paid, and no claim is marked verified by a machine.
        </p>
      </footer>
    </div>
  );
}
