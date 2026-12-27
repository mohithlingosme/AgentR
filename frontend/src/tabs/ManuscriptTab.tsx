/**
 * The draft, its integrity report, and the originality finding.
 *
 * Everything on this page is a draft that says it is a draft. The integrity report counts the markers
 * still standing in the body, the export banner repeats the platform's refusal to issue an originality
 * certificate, and the originality finding can be accepted or rejected by a human without its evidence
 * base being rewritten.
 */
import { useState } from "react";

import { api, downloadFile, getActor, saveText } from "@/api/client";
import type {
  ExportView,
  IntegrityView,
  ManuscriptView,
  NotesView,
  OriginalityReport,
  OriginalityView,
  OverlapView,
} from "@/api/types";
import { ActionButton } from "@/components/Action";
import {
  Assurance,
  AutoTable,
  Button,
  DataTable,
  EmptyState,
  ErrorState,
  Loading,
  Metric,
  Panel,
  Pill,
  StatePill,
  TextField,
  formatNumber,
  formatTime,
} from "@/components/ui";
import type { Tone } from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import type { TabProps } from "@/tabs/types";

const TEXT_FORMATS = ["markdown", "bibliography", "ris", "bibtex", "ledger", "network"];
/** The proximity grade, not the claim grade: these words describe how close the corpus looks. */
const FINDING_TONES: Record<string, Tone> = {
  STRONGLY_DIFFERENTIATED: "ok",
  DIFFERENTIATED_WITH_QUALIFICATIONS: "info",
  PARTIALLY_OVERLAPPING: "warn",
  SUBSTANTIALLY_DUPLICATED: "bad",
  INSUFFICIENT_EVIDENCE: "neutral",
};
/** LRAI-PRD-007: whether the researcher's gap survives that reading. */
const NOVELTY_TONES: Record<string, Tone> = {
  SUPPORTED: "ok",
  PROBABLE: "info",
  UNCERTAIN: "warn",
  PRE_EMPTED: "bad",
  NO_GAP: "neutral",
};
const DIMENSIONS = [
  ["topic_similarity", "topic"],
  ["question_similarity", "question"],
  ["doctrinal_overlap", "doctrine"],
  ["methodological_overlap", "method"],
  ["thesis_overlap", "thesis"],
  ["contribution_overlap", "contribution"],
] as const;

function SectionTable({ view }: { view: ManuscriptView }) {
  return (
    <DataTable
      rows={view.sections}
      rowKey={(s) => String(s.id)}
      empty="the draft has no sections yet"
      columns={[
        { key: "ord", label: "#", align: "right", render: (s) => s.ordinal },
        { key: "heading", label: "heading", render: (s) => <span className="text-[13px]">{s.heading}</span> },
        { key: "purpose", label: "purpose", render: (s) => <span className="text-[12px] text-ink-faint">{s.purpose || "—"}</span> },
        { key: "words", label: "words", align: "right", render: (s) => formatNumber(s.words) },
        { key: "claims", label: "claims", align: "right", render: (s) => formatNumber(s.claim_codes.length) },
        { key: "markers", label: "markers", align: "right", render: (s) => (s.markers.length ? <Pill tone="warn">{s.markers.length}</Pill> : <span className="text-ink-faint">0</span>) },
        { key: "state", label: "state", render: (s) => <StatePill state={s.status} /> },
        { key: "input", label: "author input", render: (s) => (s.needs_author_input ? <Pill tone="bad">needed</Pill> : <Pill tone="ok">—</Pill>) },
        { key: "model", label: "origin", render: (s) => <span className="text-[11.5px] text-ink-faint">{s.model_used || s.generated_by || "—"}</span> },
      ]}
      dense
    />
  );
}

function Integrity({ ident }: { ident: string }) {
  const view = useApi<IntegrityView>(() => api.manuscript.integrity(ident), [ident]);
  const data = view.data;
  return (
    <Panel
      title="Integrity report"
      subtitle="Markers left in the body, propositions stated as settled without verified support, and what the citation checker could not resolve."
      actions={<Button onClick={view.reload}>refresh</Button>}
    >
      {view.error && <ErrorState error={view.error} retry={view.reload} />}
      {view.loading && !data && <Loading />}
      {data && (
        <>
          <div className="flex flex-wrap gap-2 text-[12px]">
            <Pill tone="neutral">v{data.manuscript?.version} · {formatNumber(data.manuscript?.words ?? 0)} words</Pill>
            <Pill tone={(data.counts?.unresolved_markers ?? 0) ? "bad" : "ok"}>
              {formatNumber(data.counts?.unresolved_markers ?? 0)} unresolved markers
            </Pill>
            {Object.entries(data.counts ?? {}).map(([key, value]) => (
              <Pill key={key} tone={value ? "warn" : "neutral"}>{key.replace(/_/g, " ")}: {value}</Pill>
            ))}
          </div>

          {data.readiness && (
            <div className="mt-3 border-t border-rule pt-3">
              <div className="flex flex-wrap items-center gap-2">
                <p className="label-caps">readiness</p>
                <Pill
                  tone={data.readiness.level === "BLOCKING" ? "bad"
                    : data.readiness.level === "WARNING" ? "warn" : "ok"}
                >
                  {data.readiness.level}
                </Pill>
                <span className="text-[11.5px] text-ink-faint">
                  {formatNumber(data.readiness.blocking.length)} blocking ·{" "}
                  {formatNumber(data.readiness.warnings.length)} warning ·{" "}
                  {formatNumber(data.readiness.information.length)} information
                </span>
              </div>
              {[...data.readiness.blocking, ...data.readiness.warnings, ...data.readiness.information]
                .slice(0, 30)
                .map((item, index) => (
                  <p key={`${item.code}-${index}`} className={`text-[12px] ${index < data.readiness.blocking.length ? "text-oxblood" : "text-ink-soft"}`}>
                    <code className="text-[11px] text-ink-faint">{item.code}</code> {item.message}
                  </p>
                ))}
              <p className="mt-1 text-[11.5px] text-ink-faint">{data.readiness.note}</p>
            </div>
          )}

          {data.unresolved_markers?.length ? (
            <div className="mt-3">
              <p className="label-caps">markers still standing in the text</p>
              <ul className="list-disc pl-5 text-[12.5px] text-oxblood">
                {data.unresolved_markers.slice(0, 20).map((m, index) => (
                  <li key={`${m.code || m.footnote_label || "marker"}-${index}`}>
                    {m.code || (m.footnote_label ? `[^${m.footnote_label}]` : m.form || "marker")}
                    {m.reason ? ` — ${m.reason}` : ""}
                  </li>
                ))}
              </ul>
            </div>
          ) : null}

          {data.settled_language_over_unverified.length ? (
            <div className="mt-3">
              <p className="label-caps">settled language sitting on unverified support</p>
              <AutoTable rows={data.settled_language_over_unverified} empty="none" />
            </div>
          ) : null}

          {data.citation_checker && (
            <div className="mt-3">
              <p className="label-caps">citation checker</p>
              <AutoTable rows={[data.citation_checker]} empty="—" />
            </div>
          )}

          <ul className="mt-3 space-y-1">
            {(data.limits ?? []).map((limit) => (
              <li key={limit.slice(0, 40)} className="text-[12px] text-ink-faint">{limit}</li>
            ))}
          </ul>
          <Assurance items={[data.derived_by && `derived by ${data.derived_by}`, data.note, data.guarantee]} tone="warn" />
        </>
      )}
    </Panel>
  );
}

function Notes({ ident }: { ident: string }) {
  const view = useApi<NotesView>(() => api.manuscript.notes(ident), [ident]);
  const data = view.data;
  return (
    <Panel
      title="Notes and bibliography"
      subtitle="The numbered-note plan: what each footnote would say, and which claim it is standing on."
      actions={
        <div className="flex flex-wrap gap-2">
          <Button
            onClick={() => saveText(`${ident}-notes.md`, data?.notes_markdown ?? "", "text/markdown")}
            disabled={!data}
          >
            download notes
          </Button>
          <Button onClick={view.reload}>refresh</Button>
        </div>
      }
    >
      {view.error && <ErrorState error={view.error} retry={view.reload} />}
      {view.loading && !data && <Loading />}
      {data && (
        <>
          <div className="flex flex-wrap gap-2 text-[12px]">
            <Pill tone="info">{formatNumber(data.note_count)} notes planned</Pill>
            <Pill tone="neutral">style {data.manuscript?.style}</Pill>
            {Object.entries(data.bibliography_stat ?? {}).slice(0, 6).map(([key, value]) => (
              <Pill key={key} tone="neutral">{key.replace(/_/g, " ")}: {String(value)}</Pill>
            ))}
          </div>
          {data.warnings.length ? (
            <ul className="mt-2 list-disc pl-5 text-[12px] text-amber">
              {data.warnings.map((w) => <li key={w.slice(0, 40)}>{w}</li>)}
            </ul>
          ) : null}
          <DataTable
            rows={data.notes.slice(0, 40)}
            rowKey={(n) => String(n.n)}
            empty="no notes resolve yet"
            dense
            columns={[
              { key: "n", label: "#", align: "right", render: (n) => n.n ?? "—" },
              { key: "text", label: "note", render: (n) => <span className="text-[12.5px] font-serif">{n.text}</span> },
              { key: "codes", label: "claims", render: (n) => <span className="text-[11.5px] text-ink-faint">{n.codes.join(", ") || n.claim || "—"}</span> },
            ]}
          />
          <p className="mt-2 text-[11.5px] text-ink-faint">{data.docx_note}</p>
        </>
      )}
    </Panel>
  );
}

export function Originality({ ident, onChanged }: { ident: string; onChanged: () => void }) {
  const view = useApi<OriginalityView>(() => api.originality.list(ident), [ident]);
  const overlap = useApi<OverlapView>(() => api.originality.overlap(ident, { limit: 12 }), [ident]);
  const actor = getActor().name;
  const [note, setNote] = useState("");
  const report: OriginalityReport | null = view.data?.latest ?? null;

  return (
    <Panel
      title="Originality of the contribution"
      subtitle="A comparison against what this project has read, scored dimension by dimension. It is a finding to be judged, not a certificate."
      actions={
        <div className="flex flex-wrap gap-2">
          <ActionButton
            label="assess again"
            onDone={() => {
              view.reload();
              overlap.reload();
              onChanged();
            }}
            run={() => api.originality.assess(ident, { actor: actor || "workspace", persist: true, top_n: 8 })}
          />
          <Button onClick={() => { view.reload(); overlap.reload(); }}>refresh</Button>
        </div>
      }
    >
      {view.error && <ErrorState error={view.error} retry={view.reload} />}
      {view.loading && !view.data && <Loading />}
      {!report && !view.loading && (
        <EmptyState>
          no originality report yet. The pipeline writes one once there is a thesis and enough literature
          to compare against — an empty list is not a clean bill of health.
        </EmptyState>
      )}
      {report && (
        <>
          <div className="flex flex-wrap items-center gap-2 text-[12px]">
            <code className="text-slate">{report.code}</code>
            <Pill tone="neutral">v{report.version}</Pill>
            <Pill tone={FINDING_TONES[String(report.finding)] ?? "warn"}>
              corpus: {String(report.finding).toLowerCase().replace(/_/g, " ")}
            </Pill>
            <Pill tone={NOVELTY_TONES[String(report.novelty_class)] ?? "warn"}>
              gap claim: {String(report.novelty_class || "uncertain").toLowerCase().replace(/_/g, " ")}
            </Pill>
            <StatePill state={report.approval_state} />
            <span className="label-caps ml-auto">model {report.model_used || "—"}</span>
            {report.is_sample_data && <Pill tone="warn">sample data</Pill>}
          </div>

          <div className="mt-2">
            <p className="label-caps">what a gap claim rests on</p>
            <p className="text-[12px] text-ink-soft">
              {report.novelty_basis?.reason ||
                "no basis was recorded for this report: it was written before the gap-outcome vocabulary " +
                "arrived with schema step 16, so the outcome shown is the stored default, not a derivation."}
            </p>
            {Object.keys(report.novelty_basis?.legs ?? {}).length ? (
              <ul className="mt-1 grid gap-1 text-[12px] sm:grid-cols-2 lg:grid-cols-3">
                {Object.entries(report.novelty_basis?.legs ?? {}).map(([leg, met]) => (
                  <li key={leg} className="flex items-center gap-2">
                    <Pill tone={met ? "ok" : "warn"}>{met ? "on record" : "absent"}</Pill>
                    <span className="text-ink-faint">{leg.replace(/_/g, " ")}</span>
                  </li>
                ))}
              </ul>
            ) : null}
            {report.novelty_basis?.provisional_until ? (
              <p className="mt-1 text-[11.5px] text-ink-faint">
                provisional until {report.novelty_basis.provisional_until}
              </p>
            ) : null}
          </div>

          <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
            {DIMENSIONS.map(([key, label]) => {
              const value = Number((report.dimensions as Record<string, number>)?.[key] ?? 0);
              const pct = Math.round(value * (value <= 1 ? 100 : 1));
              return (
                <div key={key}>
                  <div className="flex items-center justify-between text-[11.5px]">
                    <span className="label-caps">{label} overlap</span>
                    <span className="tabular-nums text-ink-faint">{pct}%</span>
                  </div>
                  <span className="mt-1 block h-1.5 overflow-hidden rounded-full bg-paper-sunken">
                    <span
                      className={`block h-full ${pct >= 66 ? "bg-oxblood" : pct >= 33 ? "bg-amber" : "bg-verdigris"}`}
                      style={{ width: `${Math.min(100, pct)}%` }}
                    />
                  </span>
                </div>
              );
            })}
          </div>

          {report.existing_landscape && (
            <p className="mt-3 text-[13px] text-ink-soft whitespace-pre-wrap">{report.existing_landscape}</p>
          )}

          <div className="mt-3">
            <p className="label-caps">closest studies on the record</p>
            <DataTable
              rows={report.closest_studies}
              rowKey={(s) => s.code}
              empty="nothing close enough to list — check the search limitations below"
              dense
              columns={[
                { key: "code", label: "code", render: (s) => <code>{s.code}</code> },
                { key: "title", label: "study", render: (s) => <span className="text-[12.5px] font-serif">{s.title}</span> },
                { key: "year", label: "yr", align: "right", render: (s) => s.year ?? "—" },
                { key: "screen", label: "screening", render: (s) => <StatePill state={s.screening} /> },
                {
                  key: "comp",
                  label: "composite",
                  align: "right",
                  render: (s) => formatNumber(Math.round((s.scores?.composite_overlap ?? 0) * 100)) + "%",
                },
                { key: "why", label: "why it is close", render: (s) => <span className="text-[12px] text-ink-faint">{s.why}</span> },
                { key: "refs", label: "shared", render: (s) => <span className="text-[11.5px] text-ink-faint">{s.shared_refs.join(", ") || "—"}</span> },
              ]}
            />
          </div>

          {report.search_limitations.length ? (
            <div className="mt-3">
              <p className="label-caps">what this comparison could not see</p>
              <ul className="list-disc pl-5 text-[12px] text-amber">
                {report.search_limitations.map((l) => <li key={l.slice(0, 40)}>{l}</li>)}
              </ul>
            </div>
          ) : null}

          <p className="mt-3 text-[12px] text-ink-faint">{report.method_notes}</p>
          <p className="mt-1 text-[12px] text-oxblood">{report.disclaimer}</p>
          <p className="mt-1 text-[12px] text-ink-faint">certificate on record: {String(report.certificate ?? view.data?.certificate)}</p>

          <div className="mt-3 border-t border-rule pt-3">
            <p className="label-caps">your verdict on this finding</p>
            <TextField
              label="reason (goes into the methods section)"
              value={note}
              onChange={setNote}
              placeholder="why you accept or reject the comparison as it stands"
            />
            <div className="mt-2 flex flex-wrap gap-2">
              <ActionButton
                humanOnly
                tone="primary"
                label="accept the finding"
                disabled={!actor || note.trim().length < 5}
                onDone={() => { view.reload(); onChanged(); }}
                run={() => api.originality.review(ident, report.id, { verdict: "APPROVED", actor, note: note.trim() })}
              />
              <ActionButton
                humanOnly
                tone="danger"
                label="reject the finding"
                disabled={!actor || note.trim().length < 5}
                onDone={() => { view.reload(); onChanged(); }}
                run={() => api.originality.review(ident, report.id, { verdict: "REJECTED", actor, note: note.trim() })}
              />
            </div>
          </div>
        </>
      )}
      {overlap.data?.overlaps.length ? (
        <div className="mt-3">
          <p className="label-caps">overlaps the pipeline flagged</p>
          <AutoTable rows={overlap.data.overlaps as unknown as Record<string, unknown>[]} />
        </div>
      ) : null}
      <Assurance items={[view.data?.note, view.data?.certificate]} tone="warn" />
    </Panel>
  );
}

export function ManuscriptTab({ ident, onChanged }: TabProps) {
  const view = useApi<ManuscriptView>(() => api.manuscript.current(ident), [ident]);
  const actor = getActor().name;
  const [style, setStyle] = useState("");
  const [directory, setDirectory] = useState("");
  const ms = view.data?.manuscript ?? null;

  async function exportText(format: string) {
    const out = (await api.manuscript.export(ident, {
      format,
      ...(style ? { style } : {}),
      ...(ms ? { manuscript_id: ms.id } : {}),
    })) as ExportView;
    saveText(out.filename || `${ident}.${format}`, out.text ?? "", "text/plain");
  }

  const posture = view.data?.posture;

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Metric label="words in the draft" value={formatNumber(ms?.word_count ?? 0)} hint={ms ? `version ${ms.version} · ${ms.label}` : "no draft assembled"} />
        <Metric label="sections" value={formatNumber(view.data?.sections.length ?? 0)} hint={`${view.data?.coverage.substantive_without_marker ?? 0} carry text without a marker`} />
        <Metric label="markers left to resolve" value={formatNumber(ms?.markers_in_body ?? 0)} hint="each one is a place the author still has to look" />
        <Metric label="bibliography entries" value={formatNumber(ms?.bibliography_entries ?? 0)} hint={posture ? `${posture.sources_verified} of ${posture.sources} sources verified by a person` : ""} />
      </div>

      <Panel
        title="Manuscript"
        subtitle="Assembled from claim rows and their evidence; the body is markdown with the citation markers still visible."
        actions={
          <div className="flex flex-wrap gap-2">
            <ActionButton
              label="assemble body"
              onDone={() => {
                view.reload();
                onChanged();
              }}
              run={() => api.manuscript.assemble(ident, { actor: actor || "workspace" })}
            />
            <Button onClick={view.reload}>refresh</Button>
          </div>
        }
      >
        {/* `manuscript_not_found` is the honest answer for a project that has not been drafted: an
            absence, not a failure. Anything else — a 500, an unreachable backend — stays an error. */}
        {view.error && view.error.code !== "manuscript_not_found" && (
          <ErrorState error={view.error} retry={view.reload} />
        )}
        {view.loading && !view.data && <Loading />}
        {!ms && !view.loading && (
          <EmptyState>
            no manuscript version exists. The writing agent assembles one once claims have support — until
            then this tab stays empty rather than showing a placeholder draft.
            {view.error?.code === "manuscript_not_found" && (
              <span className="mt-1 block text-[12px] text-ink-faint">{view.error.message}</span>
            )}
          </EmptyState>
        )}
        {ms && (
          <div className="flex flex-wrap items-center gap-2 text-[12px]">
            <Pill tone="neutral">v{ms.version}</Pill>
            <Pill tone="neutral">{ms.kind}</Pill>
            <StatePill state={ms.status} />
            <StatePill state={ms.approval_state} />
            <Pill tone="neutral">{ms.citation_style}</Pill>
            <span className="label-caps ml-auto">by {ms.generated_by} · {ms.model_used || "no model"}</span>
            {ms.is_sample_data && <Pill tone="warn">sample data</Pill>}
          </div>
        )}
        {ms && (
          <>
            <h3 className="mt-3 text-[16px]">{ms.title}</h3>
            {ms.abstract && <p className="mt-1 text-[13px] text-ink-soft italic whitespace-pre-wrap">{ms.abstract}</p>}
            {ms.keywords?.length ? <p className="mt-1 text-[12px] text-ink-faint">keywords: {ms.keywords.join(", ")}</p> : null}
            {posture && (
              <p className="mt-2 text-[12px] text-ink-faint">
                posture: thesis {posture.thesis_state.toLowerCase().replace(/_/g, " ")} ·{" "}
                {posture.authorities_unconfirmed} authorities not citable as binding · read {formatTime(posture.generated_at)}
              </p>
            )}
            <div className="mt-3">
              <SectionTable view={view.data!} />
            </div>
            <div className="mt-3">
              <details className="surface p-2.5">
                <summary className="cursor-pointer text-[12.5px]">
                  read the assembled body ({formatNumber(ms.body_chars ?? 0)} chars)
                </summary>
                <pre className="mt-2 max-h-[32rem] overflow-auto font-mono text-[11.5px] whitespace-pre-wrap">
                  {ms.body_markdown || "the body has not been assembled yet"}
                </pre>
              </details>
            </div>
          </>
        )}
        <Assurance items={[view.data?.note, view.data?.guarantee]} />
      </Panel>

      <Panel title="Exports" subtitle="Files are produced locally and saved by you. Nothing is uploaded, and no originality certificate is written into any of them.">
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <TextField label="citation style (OSCOLA / BLUEBOOK / APA7 / CUSTOM)" value={style} onChange={setStyle} placeholder="blank = the draft's own style" />
          <TextField label="bundle sub-directory under export_dir" value={directory} onChange={setDirectory} placeholder="blank = export_dir itself" />
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          {TEXT_FORMATS.map((format) => (
            <ActionButton
              key={format}
              label={format === "markdown" ? "download markdown" : `download ${format}`}
              disabled={!ms && (format === "markdown" || format === "docx")}
              run={async () => {
                await exportText(format);
                return { status: "saved", note: `${format} written to your downloads` };
              }}
            />
          ))}
          <ActionButton
            label="download .docx"
            disabled={!ms}
            run={async () => {
              await downloadFile(`/projects/${ident}/manuscript/export`, {
                format: "docx",
                ...(style ? { style } : {}),
                ...(ms ? { manuscript_id: ms.id } : {}),
              });
              return { status: "saved", note: "docx written to your downloads" };
            }}
          />
        </div>
        <div className="mt-3 border-t border-rule pt-3">
          <p className="label-caps">write a bundle to the export directory</p>
          <p className="text-[12px] text-ink-soft">
            The bundle stays on this machine, under the configured export directory. A path that resolves
            outside it is refused.
          </p>
          <div className="mt-2">
            <ActionButton
              tone="primary"
              label="write bundle"
              confirm="bundle"
              disabled={!ms}
              run={() =>
                api.manuscript.exportBundle(ident, {
                  directory,
                  style: style || "OSCOLA",
                  actor: actor || "workspace",
                  ...(ms ? { manuscript_id: ms.id } : {}),
                })}
            />
          </div>
        </div>
      </Panel>

      {ms && <Integrity ident={ident} />}
      {ms && <Notes ident={ident} />}

      {view.data?.versions.length ? (
        <Panel title="Versions" subtitle="Every assembled version stays readable; nothing is overwritten.">
          <DataTable
            rows={view.data.versions}
            rowKey={(v) => String(v.id)}
            dense
            columns={[
              { key: "v", label: "version", render: (v) => <code>v{v.version}</code> },
              { key: "label", label: "label", render: (v) => v.label },
              { key: "kind", label: "kind", render: (v) => <Pill tone="neutral">{v.kind}</Pill> },
              { key: "words", label: "words", align: "right", render: (v) => formatNumber(v.words) },
              { key: "state", label: "state", render: (v) => <StatePill state={v.approval_state} /> },
              { key: "sample", label: "provenance", render: (v) => (v.is_sample_data ? <Pill tone="warn">sample</Pill> : <Pill tone="ok">real records</Pill>) },
              { key: "updated", label: "updated", align: "right", render: (v) => formatTime(v.updated_at) },
            ]}
          />
        </Panel>
      ) : null}

      <Originality ident={ident} onChanged={onChanged} />
    </div>
  );
}
