/**
 * The gate list every tab that touches an approval reuses.
 *
 * Approving here writes a decision row and nothing else. That is not a caveat the UI can afford to
 * bury: `performs_gated_action: false` comes back from the endpoint and is printed on the card, so a
 * researcher who approves PAYMENT_APPROVAL can read, in the same breath, that no payment happened.
 */
import { useState } from "react";
import type { ReactNode } from "react";

import { api, getActor } from "@/api/client";
import { ActionButton } from "@/components/Action";
import { Button, EmptyState, Panel, Pill, StatePill, formatMoney, formatTime } from "@/components/ui";

/**
 * A full gate row, or the lighter summary the project overview answers with. Declared structurally so
 * both shapes satisfy it without either one pretending to carry fields it does not return.
 */
export interface GateLike {
  id: number;
  gate: string;
  state: string;
  title: string;
  detail?: string;
  subject_type?: string;
  subject_id?: string | number | null;
  requested_by?: string;
  decided_by_user_id?: string | number | null;
  decided_at?: string;
  decision_note?: string;
  estimated_cost_inr?: number;
  created_at?: string;
  effect_of_approving?: string;
  does_not_do?: string;
  payload?: Record<string, unknown>;
}

function payloadText(gate: GateLike, key: string): string {
  const value = gate.payload?.[key];
  return typeof value === "string" ? value : "";
}

function GateCard({ gate, onDecided }: { gate: GateLike; onDecided: () => void }) {
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const actor = getActor();
  const pending = String(gate.state).toUpperCase() === "PENDING";

  return (
    <li className="surface p-3">
      <div className="flex flex-wrap items-center gap-2">
        <code className="text-[12.5px] text-slate">{gate.gate}</code>
        <StatePill state={gate.state} />
        {(gate.estimated_cost_inr ?? 0) > 0 && (
          <Pill tone="bad" title="what a human declared as the expected charge">
            est. {formatMoney(gate.estimated_cost_inr ?? 0)}
          </Pill>
        )}
        <span className="text-[13px]">{gate.title}</span>
      </div>
      {gate.detail && <p className="mt-1.5 text-[12.5px] text-ink-soft">{gate.detail}</p>}
      <div className="mt-2 flex flex-wrap items-center gap-2 text-[11.5px] text-ink-faint">
        <span>requested by <code>{gate.requested_by || "—"}</code></span>
        <span>· opened {formatTime(gate.created_at)}</span>
        {gate.subject_type && <span>· subject {gate.subject_type} {gate.subject_id}</span>}
        {gate.decided_by_user_id != null && <span>· decided at {formatTime(gate.decided_at)}</span>}
      </div>

      {gate.effect_of_approving && (
        <p className="mt-2 text-[12px] text-verdigris">
          approving does: <span className="text-ink-soft">{gate.effect_of_approving}</span>
        </p>
      )}
      {gate.does_not_do && (
        <p className="text-[12px] text-oxblood">
          approving does not: <span className="text-ink-soft">{gate.does_not_do}</span>
        </p>
      )}
      {payloadText(gate, "recommendation") && (
        <p className="mt-1 text-[12px] text-ink-soft">
          the deterministic score suggests: {payloadText(gate, "recommendation")}
        </p>
      )}
      {payloadText(gate, "sources") && (
        <p className="text-[12px] text-ink-faint">
          sources behind the shortlist: <span className="text-ink-soft">{payloadText(gate, "sources")}</span>
        </p>
      )}
      {payloadText(gate, "limitations") && (
        <p className="text-[12px] text-ink-faint">
          limitations: <span className="text-ink-soft">{payloadText(gate, "limitations")}</span>
        </p>
      )}

      {pending ? (
        <>
          <div className="mt-2 flex gap-2">
            <Button onClick={() => setOpen((v) => !v)} tone="primary" title="a named human signs this">
              {open ? "hide decision" : "record a decision"}
            </Button>
            <span className="self-center text-[11.5px] text-ink-faint">
              {actor.name
                ? `signed as ${actor.name} (${actor.kind})`
                : "set an operator name in the header first"}
            </span>
          </div>
          {open && (
            <div className="mt-2 space-y-2">
              <textarea
                rows={2}
                value={note}
                onChange={(event) => setNote(event.target.value)}
                placeholder="why — the note is stored with the decision"
                className="w-full rounded-sm border border-rule bg-paper-raised px-2 py-1 text-[12.5px]"
              />
              <div className="flex flex-wrap gap-2">
                <ActionButton
                  tone="primary"
                  humanOnly
                  label="approve"
                  onDone={onDecided}
                  run={() => api.approvals.decide(gate.id, { decision: "APPROVED", actor: actor.name, note })}
                />
                <ActionButton
                  tone="danger"
                  humanOnly
                  label="reject"
                  onDone={onDecided}
                  run={() => api.approvals.decide(gate.id, { decision: "REJECTED", actor: actor.name, note })}
                />
              </div>
            </div>
          )}
        </>
      ) : (
        gate.decision_note && (
          <p className="mt-2 text-[12px] text-ink-soft">
            note on the decision: <span className="text-ink">{gate.decision_note}</span>
          </p>
        )
      )}
    </li>
  );
}

export function GateList({
  gates,
  onDecided,
  title = "Approval gates",
  subtitle,
  empty,
}: {
  gates: GateLike[];
  onDecided: () => void;
  title?: ReactNode;
  subtitle?: ReactNode;
  empty?: string;
}) {
  const pendingCount = gates.filter((g) => String(g.state).toUpperCase() === "PENDING").length;
  return (
    <Panel
      title={title}
      subtitle={subtitle ?? "Nothing below is decided by automation. A gate records a person's judgement; the act it permits stays a human action."}
      actions={<Pill tone={pendingCount ? "warn" : "neutral"}>{pendingCount} waiting</Pill>}
    >
      {gates.length === 0 ? (
        <EmptyState>{empty ?? "no gate has been opened for this project yet"}</EmptyState>
      ) : (
        <ul className="space-y-2.5">
          {gates.map((gate) => (
            <GateCard key={gate.id} gate={gate} onDecided={onDecided} />
          ))}
        </ul>
      )}
    </Panel>
  );
}
