/**
 * The research protocol: fifteen fields that state the method before the work.
 *
 * Generation only fills a field from rows that exist. A field with nothing behind it comes back
 * `needs_input` with a `why_empty`, and the UI keeps that visible rather than letting a model write a
 * plausible methodology. Editing and approving are separate human acts, and each one supersedes the
 * previous version instead of overwriting it.
 */
import { useState } from "react";

import { api, getActor, saveText } from "@/api/client";
import type { ProtocolField, ProtocolHistoryRow, ProtocolRow, ProtocolView } from "@/api/types";
import { ActionButton } from "@/components/Action";
import {
  Assurance,
  Button,
  DataTable,
  EmptyState,
  ErrorState,
  Loading,
  Panel,
  Pill,
  StatePill,
  formatTime,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import type { TabProps } from "@/tabs/types";

const FIELD_STATE_TONE: Record<string, "ok" | "warn" | "info" | "machine"> = {
  human_written: "ok",
  derived: "info",
  needs_input: "warn",
};

function FieldCard({
  name,
  entry,
  code,
  ident,
  onSaved,
}: {
  name: string;
  entry: ProtocolField;
  code: string;
  ident: string;
  onSaved: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(entry.value ?? "");
  const actor = getActor().name;

  return (
    <div className="surface p-3">
      <div className="flex flex-wrap items-center gap-2">
        <h4 className="text-[13.5px]">{entry.label || name.replace(/_/g, " ")}</h4>
        <Pill tone={FIELD_STATE_TONE[entry.state] ?? "neutral"}>{entry.state.replace(/_/g, " ")}</Pill>
        <code className="ml-auto text-[11px] text-ink-faint">{name}</code>
      </div>

      {editing ? (
        <div className="mt-2 space-y-2">
          <textarea
            rows={8}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            className="w-full rounded-sm border border-slate/50 bg-paper-raised px-2 py-1.5 text-[13px]"
          />
          <div className="flex flex-wrap gap-2">
            <ActionButton
              humanOnly
              tone="primary"
              label="save this field"
              disabled={!actor}
              onDone={() => {
                setEditing(false);
                onSaved();
              }}
              run={async () =>
                (await api.planning.editProtocol(ident, code, {
                  fields: { [name]: draft },
                  actor,
                  note: `edited ${name} from the workspace`,
                }))}
            />
            <Button onClick={() => { setEditing(false); setDraft(entry.value ?? ""); }}>cancel</Button>
          </div>
        </div>
      ) : (
        <>
          <p className="mt-2 text-[13px] whitespace-pre-wrap">
            {entry.value || <span className="text-ink-faint">(empty)</span>}
          </p>
          {entry.basis?.length ? (
            <p className="mt-2 text-[11.5px] text-ink-faint">
              from records: {entry.basis.map((b) => String(b)).join(", ")}
            </p>
          ) : null}
          {entry.why_empty && entry.state === "needs_input" && (
            <p className="mt-1.5 text-[11.5px] text-amber">why it is empty: {entry.why_empty}</p>
          )}
          <Button
            onClick={() => { setDraft(entry.value ?? ""); setEditing(true); }}
          >
            edit
          </Button>
        </>
      )}
    </div>
  );
}

export function ProtocolTab({ ident, onChanged }: TabProps) {
  const protocol = useApi<ProtocolView>(() => api.planning.protocol(ident), [ident]);
  const actor = getActor().name;
  const row: ProtocolRow | null = protocol.data?.protocol ?? null;

  async function downloadMarkdown() {
    const out = await api.planning.protocolMarkdown(ident) as { markdown: string; code: string };
    saveText(`${out.code ?? ident}-protocol.md`, out.markdown, "text/markdown");
  }

  return (
    <div className="space-y-4">
      <Panel
        title="Research protocol"
        subtitle="Method, scope and limits, field by field, with the records each field was derived from."
        actions={
          <div className="flex flex-wrap gap-2">
            <ActionButton
              label="generate a draft"
              onDone={() => {
                protocol.reload();
                onChanged();
              }}
              run={async () => (await api.planning.generateProtocol(ident, { actor }))}
            />
            <Button onClick={downloadMarkdown} disabled={!row}>
              download markdown
            </Button>
            <Button onClick={protocol.reload}>refresh</Button>
          </div>
        }
      >
        {protocol.error && <ErrorState error={protocol.error} retry={protocol.reload} />}
        {protocol.loading && !protocol.data && <Loading />}
        {!row && !protocol.loading && (
          <EmptyState>
            {protocol.data?.how_to_start
              ? `no protocol yet — start one with ${protocol.data.how_to_start}`
              : "no protocol yet"}
          </EmptyState>
        )}
        {row && (
          <div className="flex flex-wrap items-center gap-2 text-[12px]">
            <code className="text-slate">{row.code}</code>
            <Pill tone="neutral">version {row.version}</Pill>
            <StatePill state={row.state} />
            <Pill tone={row.missing_fields.length ? "warn" : "ok"}>
              {row.filled}/{row.field_order.length} fields filled
            </Pill>
            {row.approved_by && <Pill tone="ok">approved by {row.approved_by}</Pill>}
            <span className="label-caps ml-auto">generated by {row.generated_by || "—"}</span>
          </div>
        )}
        {row?.missing_fields.length ? (
          <p className="mt-2 text-[12px] text-amber">
            still needing a person: {row.missing_fields.join(", ")}
          </p>
        ) : null}
        <Assurance items={[row?.note, protocol.data?.note]} />
      </Panel>

      {row && (
        <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
          {row.field_order.map((name) => (
            <FieldCard
              key={name}
              name={name}
              code={row.code}
              ident={ident}
              entry={row.fields[name] ?? { label: name, value: "", state: "needs_input", basis: [], why_empty: "not present in this version" }}
              onSaved={() => {
                protocol.reload();
                onChanged();
              }}
            />
          ))}
        </div>
      )}

      {row && (
        <Panel
          title="Decision"
          subtitle="Approving freezes this version as the plan the project follows. It changes no other state and performs no research."
        >
          <div className="flex flex-wrap gap-2">
            <ActionButton
              humanOnly
              tone="primary"
              label="approve protocol"
              disabled={!actor || row.state === "APPROVED"}
              onDone={() => {
                protocol.reload();
                onChanged();
              }}
              run={() =>
                api.planning.approveProtocol(ident, row.code, {
                  approve: true,
                  actor,
                  note: "reviewed field by field in the workspace",
                })}
            />
            <ActionButton
              humanOnly
              tone="danger"
              label="reject"
              disabled={!actor}
              onDone={() => {
                protocol.reload();
                onChanged();
              }}
              run={() =>
                api.planning.approveProtocol(ident, row.code, {
                  approve: false,
                  actor,
                  note: "rejected from the workspace",
                })}
            />
          </div>
          <p className="mt-2 text-[11.5px] text-ink-faint">
            gate <code>{row.gate}</code> · settled only by a human: {String(row.settled_only_by_human)}
          </p>
        </Panel>
      )}

      <Panel title="Versions" subtitle="An edit writes a new version; the old one stays readable.">
        <DataTable
          rows={(protocol.data?.versions ?? []) as ProtocolHistoryRow[]}
          rowKey={(v) => String(v.code)}
          empty="only one version exists"
          columns={[
            { key: "code", label: "code", render: (v) => <code>{v.code}</code> },
            { key: "version", label: "ver", align: "right", render: (v) => v.version },
            { key: "state", label: "state", render: (v) => <StatePill state={v.state} /> },
            { key: "current", label: "current", render: (v) => (v.is_current ? <Pill tone="info">yes</Pill> : <span className="text-ink-faint">—</span>) },
            { key: "who", label: "people", render: (v) => <span className="text-[12px]">{[v.generated_by && `gen ${v.generated_by}`, v.edited_by && `ed ${v.edited_by}`, v.approved_by && `ok ${v.approved_by}`].filter(Boolean).join(" · ") || "—"}</span> },
            { key: "missing", label: "gaps", render: (v) => <span className="text-[12px] text-ink-faint">{v.missing_fields.length ? v.missing_fields.join(", ") : "none"}</span> },
            { key: "updated", label: "updated", align: "right", render: (v) => formatTime(v.updated_at) },
          ]}
          dense
        />
      </Panel>
    </div>
  );
}
