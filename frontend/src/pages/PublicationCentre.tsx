/**
 * Publication / CFP centre: the sixteen-artifact package manifest, human final approval and calls.
 *
 * A package is assembled from supplied contents and review passes; a restricted artifact is listed
 * REFUSED_RIGHTS and blocks assembly rather than being exported. Approval needs a named human and
 * the package's own code — nothing here submits, emails or pays.
 */
import { useState } from "react";

import { api } from "@/api/client";
import {
  AutoTable,
  Button,
  ErrorState,
  Loading,
  Panel,
  StatePill,
  TextArea,
  TextField,
} from "@/components/ui";
import { useApi } from "@/hooks/useApi";
import { ActionFeedback, PageHeading, actorName, firstRows, rowsOf, useAction } from "@/pages/growthShared";

interface Artifact {
  key: string;
  label: string;
  required: boolean;
  conditional: boolean;
}

function contentsTemplate(artifacts: Artifact[]): string {
  const required = artifacts.filter((a) => a.required && a.key !== "package_manifest");
  if (!required.length) return "{}";
  return JSON.stringify(
    Object.fromEntries(required.map((a) => [a.key, `[${a.label} — replace with the real content]`])),
    null,
    2,
  );
}

export function PublicationCentre() {
  const spec = useApi<Record<string, unknown>>(() => api.growth.publicationSpec(), []);

  const [ident, setIdent] = useState("");
  const project = ident.trim();
  const packages = useApi<Record<string, unknown>>(
    () => (project ? api.growth.packages(project) : Promise.resolve(null)),
    [project],
  );
  const cfp = useApi<Record<string, unknown>>(
    () => (project ? api.growth.cfp(project) : Promise.resolve(null)),
    [project],
  );

  const assemble = useAction();
  const approve = useAction();

  const [contentsText, setContentsText] = useState("");
  const [blockedText, setBlockedText] = useState("");
  const [assembleError, setAssembleError] = useState<string | null>(null);
  const [packageId, setPackageId] = useState("");
  const [confirmCode, setConfirmCode] = useState("");
  const [approveNote, setApproveNote] = useState("");

  const passes = firstRows(spec.data, "review_passes");
  const artifacts = rowsOf(spec.data, "artifacts") as unknown as Artifact[];

  const submitAssemble = async () => {
    setAssembleError(null);
    let contents: unknown;
    try {
      contents = JSON.parse(contentsText || "{}");
    } catch {
      setAssembleError("contents must be a JSON object keyed by artifact");
      return;
    }
    if (!contents || typeof contents !== "object" || Array.isArray(contents)) {
      setAssembleError("contents must be a JSON object keyed by artifact");
      return;
    }
    const blocked = blockedText
      .split(/[\n,]/)
      .map((token) => token.trim())
      .filter(Boolean);
    const reviewPasses = passes.map((p) => ({ pass: String(p.key), severity: "CLEAR" }));
    const value = await assemble.run(() =>
      api.growth.assemblePackage(project, {
        actor: actorName(),
        contents,
        rights_blocked_tokens: blocked,
        review_passes: reviewPasses,
      }),
    );
    if (value && typeof value === "object") {
      const pkg = (value as Record<string, unknown>).package as Record<string, unknown> | undefined;
      if (pkg?.id !== undefined) setPackageId(String(pkg.id));
      packages.reload();
    }
  };

  const submitApprove = async () => {
    const value = await approve.run(() =>
      api.growth.approvePackage(packageId.trim(), {
        actor: actorName(),
        confirm_code: confirmCode,
        note: approveNote,
      }),
    );
    if (value) packages.reload();
  };

  const packageRows = firstRows(packages.data, "packages", "items");
  const assembled = (assemble.result ?? null) as Record<string, unknown> | null;
  const pkg = (assembled?.package ?? null) as Record<string, unknown> | null;
  const manifest = rowsOf(pkg, "manifest");
  const approvedPkg = (approve.result as Record<string, unknown> | null)?.package as Record<string, unknown> | undefined;
  const cfpRows = firstRows(cfp.data, "cfps", "calls", "items");

  return (
    <div className="space-y-5">
      <PageHeading
        eyebrow="Manuscripts & Publication"
        title="Publication / CFP centre"
        lede="Sixteen-artifact package manifest with conditional artifacts marked NOT_APPLICABLE with a reason. Restricted text is never exported; final approval is a named human's signature on the package code."
        actions={<Button onClick={() => { spec.reload(); if (project) { packages.reload(); cfp.reload(); } }}>refresh</Button>}
      />

      {spec.error && <ErrorState error={spec.error} retry={spec.reload} />}
      {spec.loading && !spec.data && <Loading />}
      {spec.data && (
        <Panel
          title={`Artifact manifest (${artifacts.length} artifacts)`}
          subtitle={String(spec.data.note ?? "")}
        >
          <AutoTable rows={artifacts as unknown as Record<string, unknown>[]} maxColumns={5} />
        </Panel>
      )}

      <Panel title="Open a project" subtitle="Enter the project code to assemble packages and read its calls for papers.">
        <div className="min-w-[260px] max-w-[420px]">
          <TextField label="project code" value={ident} onChange={setIdent} placeholder="PRJ-…" />
        </div>
      </Panel>

      {project && (
        <>
          <div className="grid gap-4 xl:grid-cols-2">
            <Panel
              title="Assemble a submission package"
              subtitle="Contents are supplied per artifact key. Tokens in the rights-blocked list cause a matching artifact to be listed REFUSED_RIGHTS and exclude its text."
            >
              <div className="space-y-3">
                <div className="flex flex-wrap gap-2">
                  <Button onClick={() => setContentsText(contentsTemplate(artifacts))} disabled={!artifacts.length}>
                    insert required-artifact template
                  </Button>
                  <Button onClick={() => setContentsText("{}")}>clear</Button>
                </div>
                <TextArea label="contents (JSON object)" value={contentsText} onChange={setContentsText} rows={10} />
                <TextField
                  label="rights-blocked tokens"
                  value={blockedText}
                  onChange={setBlockedText}
                  hint="comma or newline separated tokens that must never be exported"
                />
                {assembleError && <ErrorState error={new Error(assembleError)} />}
                <Button tone="primary" onClick={submitAssemble} disabled={assemble.busy}>
                  assemble package
                </Button>
                {assemble.error != null && <ErrorState error={assemble.error} />}
                {pkg && (
                  <div className="space-y-2">
                    <p className="text-[12.5px]">
                      package {String(pkg.package_code ?? pkg.id ?? "")} · status <StatePill state={String(pkg.status ?? "")} />
                    </p>
                    <AutoTable rows={manifest} maxColumns={4} empty="no manifest rows" />
                  </div>
                )}
              </div>
            </Panel>

            <Panel
              title="Human final approval"
              subtitle="Type the package code exactly. A machine actor is refused with 403 and a wrong code with 400; approval records a decision and performs no submission."
            >
              <div className="space-y-3">
                <TextField label="package id" value={packageId} onChange={setPackageId} placeholder="1" />
                <Button
                  onClick={() => {
                    const code = pkg?.package_code;
                    if (code !== undefined) setConfirmCode(String(code));
                  }}
                  disabled={!pkg?.package_code}
                >
                  use assembled package code
                </Button>
                <TextField label="confirm package code" value={confirmCode} onChange={setConfirmCode} />
                <TextField label="note" value={approveNote} onChange={setApproveNote} />
                <Button tone="primary" onClick={submitApprove} disabled={approve.busy || !packageId.trim() || !confirmCode.trim()}>
                  approve package (human)
                </Button>
                <ActionFeedback action={approve} max={1400} />
                {approvedPkg && (
                  <p className="text-[12.5px]">
                    readiness: <StatePill state={String(approvedPkg.readiness_state ?? "")} />
                  </p>
                )}
              </div>
            </Panel>
          </div>

          <div className="grid gap-4 xl:grid-cols-2">
            <Panel title="Stored packages" subtitle="Every assembled package for this project.">
              {packages.error && <ErrorState error={packages.error} retry={packages.reload} />}
              {packages.loading && !packages.data && <Loading />}
              {packages.data && <AutoTable rows={packageRows} maxColumns={6} empty="no packages assembled yet" />}
            </Panel>

            <Panel title="Calls for papers" subtitle="Stored calls for this project, with deadlines and evidence.">
              {cfp.error && <ErrorState error={cfp.error} retry={cfp.reload} />}
              {cfp.loading && !cfp.data && <Loading />}
              {cfp.data && <AutoTable rows={cfpRows} maxColumns={6} empty="no calls stored for this project yet" />}
            </Panel>
          </div>
        </>
      )}
    </div>
  );
}
