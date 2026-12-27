/**
 * Literature library: identifier-first paper records and the external tool register.
 *
 * Deduplication is by identifier (DOI, ISBN, URL, OpenAlex id), never by title. Two tools returning
 * the same paper is not corroboration, and a tool's declared status is shown as declared.
 */
import { useState } from "react";

import { api } from "@/api/client";
import {
  AutoTable,
  Button,
  ErrorState,
  Loading,
  Panel,
  Pill,
  TextArea,
  TextField,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import { ActionFeedback, PageHeading, actorName, firstRows, useAction } from "@/pages/growthShared";

export function LibraryPage() {
  const tools = useApi<Record<string, unknown>>(() => api.growth.researchTools(), []);
  const runs = useApi<Record<string, unknown>>(() => api.growth.toolRuns(), []);
  const search = useAction();
  const ingest = useAction();

  const [ident, setIdent] = useState("");
  const [query, setQuery] = useState("");
  const [ingestText, setIngestText] = useState(
    '{"title": "Paper title", "doi": "10.1000/example", "url": "https://example.org/paper"}',
  );
  const [ingestError, setIngestError] = useState<string | null>(null);

  const project = ident.trim();
  const toolRows = firstRows(tools.data, "tools");
  const runRows = firstRows(runs.data, "runs", "items");

  const runSearch = async () => {
    const value = await search.run(() =>
      api.library.search({
        actor: actorName(),
        query,
        project: project || undefined,
      }),
    );
    if (value) {
      tools.reload();
      runs.reload();
    }
  };

  const runIngest = async () => {
    setIngestError(null);
    let item: unknown;
    try {
      item = JSON.parse(ingestText);
    } catch {
      setIngestError("the record must be a JSON object");
      return;
    }
    if (!item || typeof item !== "object" || Array.isArray(item)) {
      setIngestError("the record must be a JSON object");
      return;
    }
    const value = await ingest.run(() =>
      api.library.ingest({ actor: actorName(), project: project || undefined, ...(item as Record<string, unknown>) }),
    );
    if (value) runs.reload();
  };

  const searchRows = firstRows(search.result, "results", "papers", "sources", "items");
  const searchRaw = search.result && !searchRows.length ? [search.result as Record<string, unknown>] : [];

  return (
    <div className="space-y-5">
      <PageHeading
        eyebrow="Research Intelligence"
        title="Literature library"
        lede="Records arrive with an identifier or they do not arrive. Deduplication merges on DOI, ISBN, URL or OpenAlex id — never on title — and agreement between two tools is never treated as corroboration."
        actions={<Button onClick={() => { tools.reload(); runs.reload(); }}>refresh</Button>}
      />

      <Panel title="Project scope (optional)" subtitle="Leave blank to search the shared library; set a project code to attach results to that project.">
        <div className="min-w-[260px] max-w-[420px]">
          <TextField label="project code" value={ident} onChange={setIdent} placeholder="PRJ-…" />
        </div>
      </Panel>

      <div className="grid gap-4 xl:grid-cols-2">
        <Panel
          title="Search available sources"
          subtitle="Uses only adapters that are honestly available in this build. Unverified tools are not called."
        >
          <div className="space-y-3">
            <TextField label="query" value={query} onChange={setQuery} placeholder="deepfake liability India" />
            <Button tone="primary" onClick={runSearch} disabled={search.busy || !query.trim()}>
              search library
            </Button>
            {search.error != null && <ErrorState error={search.error} />}
            {search.result != null && (
              <>
                {searchRows.length > 0 ? (
                  <AutoTable rows={searchRows} maxColumns={6} />
                ) : (
                  <AutoTable rows={searchRaw} maxColumns={5} />
                )}
              </>
            )}
          </div>
        </Panel>

        <Panel
          title="Import a record by identifier"
          subtitle="Manual import is the fallback for Sider Scholar (UNAVAILABLE_NOT_VERIFIED) and other unverified tools. A record with no identifier is refused."
        >
          <div className="space-y-3">
            <TextArea label="record (JSON object)" value={ingestText} onChange={setIngestText} rows={4} />
            {ingestError && <ErrorState error={new Error(ingestError)} />}
            <Button onClick={runIngest} disabled={ingest.busy}>
              import record
            </Button>
            <ActionFeedback action={ingest} max={1400} />
          </div>
        </Panel>
      </div>

      <Panel
        title="External tool register"
        subtitle="Declared status, not wishful status. Sider Scholar cannot be connected here; Zotero Local API is loopback-only."
      >
        {tools.error && <ErrorState error={tools.error} retry={tools.reload} />}
        {tools.loading && !tools.data && <Loading />}
        {tools.data && <AutoTable rows={toolRows} maxColumns={7} empty="no tools registered" />}
      </Panel>

      <Panel title="External tool runs" subtitle="Every external run recorded, with what was imported and any error.">
        {runs.error && <ErrorState error={runs.error} retry={runs.reload} />}
        {runs.data && <AutoTable rows={runRows} maxColumns={7} empty="no tool runs recorded yet" />}
      </Panel>

      <p className="text-[12px] text-ink-faint">
        <Pill tone="info">identifier-first</Pill>{" "}
        A duplicate paper returned by two external tools is one record, not two confirmations.
      </p>
    </div>
  );
}
