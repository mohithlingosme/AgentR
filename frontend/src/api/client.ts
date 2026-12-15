/**
 * The single place the UI talks to the backend.
 *
 * Three things are deliberate here:
 *
 * 1. Every request carries `X-Actor`. Several endpoints are human-only, so the actor name and
 *    kind are the caller's identity, not decoration — see `setActor` below.
 * 2. Errors are re-thrown as `ApiError` carrying the backend envelope
 *    (`{error: {code, message, kind, request_id}}`), because a refusal such as
 *    "the evidence ledger needs a named human signer" is information the UI must show, not hide.
 * 3. The API key lives in module memory only. It is never written to localStorage, never
 *    logged, and never read from a file.
 */

export const API_PREFIX = "/api/v1";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly kind: string;
  readonly requestId: string;
  readonly fields: unknown;
  /**
   * The rest of the backend's error object, verbatim. A refusal often carries what the researcher can
   * do instead (`human_steps`, `allowed`, `record_verdict_via`), and that guidance is content, not noise.
   */
  readonly details: Record<string, unknown>;

  constructor(status: number, payload: unknown, fallbackMessage: string) {
    const shape = (payload ?? {}) as { error?: Record<string, unknown> };
    const err = shape.error ?? {};
    super(String(err.message || fallbackMessage));
    this.name = "ApiError";
    this.status = status;
    this.code = String(err.code || "unknown_error");
    this.kind = String(err.kind || "");
    this.requestId = String(err.request_id || "");
    this.fields = err.fields ?? null;
    this.details = err;
  }
}

export type ActorKind = "user" | "machine" | "system";

interface ActorState {
  name: string;
  kind: ActorKind;
}

const ACTOR_STORAGE_KEY = "legalresearch.actor";

let actor: ActorState = readStoredActor();
let sessionApiKey = "";

function readStoredActor(): ActorState {
  try {
    const raw = localStorage.getItem(ACTOR_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<ActorState>;
      const name = String(parsed.name ?? "").trim();
      if (name) {
        return { name, kind: (parsed.kind === "machine" || parsed.kind === "system") ? parsed.kind : "user" };
      }
    }
  } catch {
    /* a corrupt preference is not worth an error banner */
  }
  return { name: "", kind: "user" };
}

/** Who the backend will hold responsible for this click. Human-only gates refuse an empty name. */
export function getActor(): ActorState {
  return actor;
}

export function setActor(name: string, kind: ActorKind = "user"): ActorState {
  actor = { name: name.trim(), kind };
  try {
    localStorage.setItem(ACTOR_STORAGE_KEY, JSON.stringify(actor));
  } catch {
    /* private-mode browsers refuse; the value still works for this session */
  }
  return actor;
}

/** In-memory only. Reloading the page forgets it, which is the intended behaviour. */
export function setApiKey(value: string): void {
  sessionApiKey = value.trim();
}

export function hasApiKey(): boolean {
  return sessionApiKey.length > 0;
}

export function hasActor(): boolean {
  return actor.name.length > 0;
}

/** A list value is sent as repeated parameters, which is how FastAPI reads `list[str]` queries. */
type QueryValue = string | number | boolean | null | undefined | readonly (string | number | boolean)[];
type Query = Record<string, QueryValue>;

function withQuery(path: string, query?: Query): string {
  if (!query) return API_PREFIX + path;
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    if (Array.isArray(value)) {
      for (const item of value) {
        if (item !== "" && item !== null && item !== undefined) params.append(key, String(item));
      }
      continue;
    }
    params.set(key, String(value));
  }
  const qs = params.toString();
  return API_PREFIX + path + (qs ? `?${qs}` : "");
}

export interface RequestOptions {
  body?: unknown;
  query?: Query;
  signal?: AbortSignal;
}

async function request<T>(method: string, path: string, options: RequestOptions = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (actor.name) {
    headers["X-Actor"] = actor.name;
    headers["X-Actor-Kind"] = actor.kind;
  }
  if (sessionApiKey) headers["X-API-Key"] = sessionApiKey;

  let response: Response;
  try {
    response = await fetch(withQuery(path, options.query), {
      method,
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal,
    });
  } catch (exc) {
    throw new ApiError(0, null, `the backend is not reachable: ${describe(exc)}`);
  }

  const text = await response.text();
  let payload: unknown = null;
  if (text) {
    try {
      payload = JSON.parse(text);
    } catch {
      payload = { error: { code: "non_json_response", message: text.slice(0, 400), kind: "transport" } };
    }
  }
  if (!response.ok) throw new ApiError(response.status, payload, `HTTP ${response.status}`);
  return payload as T;
}

/** Multipart upload: the browser sets the boundary, so no Content-Type is sent here. */
async function upload<T>(path: string, form: FormData): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (actor.name) {
    headers["X-Actor"] = actor.name;
    headers["X-Actor-Kind"] = actor.kind;
  }
  if (sessionApiKey) headers["X-API-Key"] = sessionApiKey;
  let response: Response;
  try {
    response = await fetch(API_PREFIX + path, { method: "POST", headers, body: form });
  } catch (exc) {
    throw new ApiError(0, null, `the backend is not reachable: ${describe(exc)}`);
  }
  const payload = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(response.status, payload, `HTTP ${response.status}`);
  return payload as T;
}

function describe(exc: unknown): string {
  return exc instanceof Error ? exc.message : String(exc);
}

/**
 * Fetch a binary artefact (the `.docx` export) and hand it to the browser as a download.
 *
 * It cannot go through `request`, which parses JSON: the docx endpoint answers with bytes and a
 * `Content-Disposition` filename, and reading those bytes as text would corrupt them.
 */
export async function downloadFile(path: string, query?: Query): Promise<void> {
  const headers: Record<string, string> = {};
  if (actor.name) {
    headers["X-Actor"] = actor.name;
    headers["X-Actor-Kind"] = actor.kind;
  }
  if (sessionApiKey) headers["X-API-Key"] = sessionApiKey;
  let response: Response;
  try {
    response = await fetch(withQuery(path, query), { headers });
  } catch (exc) {
    throw new ApiError(0, null, `the backend is not reachable: ${describe(exc)}`);
  }
  if (!response.ok) {
    const payload = await response.json().catch(() => null);
    throw new ApiError(response.status, payload, `HTTP ${response.status}`);
  }
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename="?([^";]+)"?/i.exec(disposition);
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = match?.[1] ?? "download.bin";
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

const get = <T>(path: string, query?: Query) => request<T>("GET", path, { query });
const post = <T>(path: string, body?: unknown, query?: Query) => request<T>("POST", path, { body, query });
const patch = <T>(path: string, body?: unknown) => request<T>("PATCH", path, { body });
const put = <T>(path: string, body?: unknown) => request<T>("PUT", path, { body });
const del = <T>(path: string, body?: unknown) => request<T>("DELETE", path, { body });

/**
 * Endpoints exactly as the routers declare them, grouped by the OpenAPI tag that owns them.
 *
 * Two things a caller must not forget. `confirm_code` on the destructive calls is a backend
 * requirement — a project, job, claim or question is never deleted on a single click — so the
 * helpers take it as an argument instead of hiding it. And the bodies marked *human-only* are
 * refused with `403` unless `X-Actor` names a person: see `setActor`.
 */
export const api = {
  system: {
    root: () => request<unknown>("GET", "/", {}),
    health: () => get("/health"),
    stats: () => get("/stats"),
    settings: () => get("/settings"),
    providers: () => get("/providers"),
    /** Asks the local runtime which models it holds. Sends no prompt, no credential. */
    model: () => get("/system/model"),
    schema: () => get("/schema"),
  },
  ops: {
    diagnostics: () => get("/ops/diagnostics"),
    exportDiagnostics: (body?: Record<string, unknown>) =>
      post("/ops/diagnostics/export", body ?? {}),
    logs: (q?: Query) => get("/ops/logs", q),
    storage: () => get("/ops/storage"),
    /** dry_run defaults to true; a real cleanup needs confirm "CLEAN CACHE" */
    cleanup: (body: Record<string, unknown>) => post("/ops/cache-cleanup", body),
    integrity: () => post("/ops/integrity-check", {}),
    backups: () => get("/ops/backups"),
    createBackup: (body: Record<string, unknown>) => post("/ops/backups", body),
    verifyBackup: (name: string) =>
      post(`/ops/backups/${encodeURIComponent(name)}/verify`, {}),
    /** human-only, confirm "RESTORE" */
    restoreBackup: (body: Record<string, unknown>) => post("/ops/backups/restore", body),
    recovery: (q?: Query) => get("/ops/recovery", q),
    /** human-only when dry_run is false; confirm "RECONCILE" */
    reconcile: (body: Record<string, unknown>) => post("/ops/recovery/reconcile", body),
    exportProject: (ident: string, q?: Query) => get(`/ops/projects/${ident}/export`, q),
    /** human-only, confirm "IMPORT" */
    importProject: (body: Record<string, unknown>) => post("/ops/projects/import", body),
    maintenanceJobs: () => get("/ops/maintenance/jobs"),
    createMaintenanceJob: (body: Record<string, unknown>) =>
      post("/ops/maintenance/jobs", body),
    version: () => get("/ops/version"),
  },
  profile: {
    /** The saved researcher profile, reused by topic discovery and venue matching. */
    read: () => get("/profile"),
    save: (body: Record<string, unknown>) => put("/profile", body),
  },
  projects: {
    list: (q?: Query) => get("/projects", q),
    create: (body: Record<string, unknown>) => post("/projects", body),
    /** Read-only: is the labelled sample project on file. Writes nothing. */
    sampleState: () => get("/projects/sample/exists"),
    /** human-only, and needs `confirm_code` equal to the sample project's own code */
    seedSample: (body: Record<string, unknown>) => post("/projects/sample", body),
    one: (ident: string) => get(`/projects/${ident}`),
    update: (ident: string, body: Record<string, unknown>) => patch(`/projects/${ident}`, body),
    remove: (ident: string, body: Record<string, unknown>) => del(`/projects/${ident}`, body),
    overview: (ident: string) => get(`/projects/${ident}/overview`),
    stages: (ident: string) => get(`/projects/${ident}/stages`),
    setStage: (ident: string, body: Record<string, unknown>) => post(`/projects/${ident}/stage`, body),
    documents: (ident: string) => get(`/projects/${ident}/documents`),
    documentSearch: (ident: string, q: Query) => get(`/projects/${ident}/document-search`, q),
  },
  planning: {
    topics: (ident: string, q?: Query) => get(`/projects/${ident}/topics`, q),
    generateTopics: (ident: string, body?: Record<string, unknown>) =>
      post(`/projects/${ident}/topics/generate`, body ?? {}),
    topic: (ident: string, code: string) => get(`/projects/${ident}/topics/${code}`),
    /** human-only */
    decideTopic: (ident: string, code: string, body: Record<string, unknown>) =>
      post(`/projects/${ident}/topics/${code}/decision`, body),
    /** human-only */
    promoteTopic: (ident: string, code: string, body: Record<string, unknown>) =>
      post(`/projects/${ident}/topics/${code}/promote`, body),
    protocol: (ident: string) => get(`/projects/${ident}/protocol`),
    generateProtocol: (ident: string, body?: Record<string, unknown>) =>
      post(`/projects/${ident}/protocol/generate`, body ?? {}),
    protocolHistory: (ident: string) => get(`/projects/${ident}/protocol/history`),
    protocolMarkdown: (ident: string) => get(`/projects/${ident}/protocol/markdown`),
    editProtocol: (ident: string, code: string, body: Record<string, unknown>) =>
      patch(`/projects/${ident}/protocol/${code}`, body),
    /** human-only */
    approveProtocol: (ident: string, code: string, body: Record<string, unknown>) =>
      post(`/projects/${ident}/protocol/${code}/approve`, body),
    summary: (ident: string) => get(`/projects/${ident}/planning/summary`),
  },
  questions: {
    list: (ident: string, q?: Query) => get(`/projects/${ident}/questions`, q),
    create: (ident: string, body: Record<string, unknown>) => post(`/projects/${ident}/questions`, body),
    one: (qid: string) => get(`/questions/${qid}`),
    update: (qid: string, body: Record<string, unknown>) => patch(`/questions/${qid}`, body),
    remove: (qid: string, body: Record<string, unknown>) => del(`/questions/${qid}`, body),
    gaps: (ident: string, q?: Query) => get(`/projects/${ident}/gaps`, q),
    /** human-only */
    reviewGap: (ident: string, gapId: number | string, body: Record<string, unknown>) =>
      post(`/projects/${ident}/gaps/${gapId}/review`, body),
  },
  pipeline: {
    steps: (ident: string) => get(`/projects/${ident}/pipeline`),
    checkpoints: (ident: string) => get(`/projects/${ident}/pipeline/checkpoints`),
    runs: (ident: string) => get(`/projects/${ident}/runs`),
    runTasks: (runId: number | string) => get(`/runs/${runId}/tasks`),
    run: (ident: string, body: Record<string, unknown>) => post(`/projects/${ident}/pipeline/run`, body),
    resume: (ident: string, body?: Record<string, unknown>) =>
      post(`/projects/${ident}/pipeline/resume`, body ?? {}),
    tasks: (ident: string, q?: Query) => get(`/projects/${ident}/tasks`, q),
  },
  flow: {
    /** read-only: the seven phases, the next human action, and what is already on record */
    status: (ident: string) => get(`/projects/${ident}/flow`),
    /** every project's active or latest run, for the home console */
    runs: () => get("/flow/runs"),
    /** THE one-click entry point: the backend thread runs until the next human decision */
    start: (ident: string, body?: Record<string, unknown>) =>
      post(`/projects/${ident}/flow/start`, body ?? {}),
    /** resume a paused run; it never resolves a human gate */
    resume: (ident: string, body?: Record<string, unknown>) =>
      post(`/projects/${ident}/flow/resume`, body ?? {}),
    cancel: (ident: string, body?: Record<string, unknown>) =>
      post(`/projects/${ident}/flow/cancel`, body ?? {}),
    /** the active or most recent run plus ten-run history */
    run: (ident: string) => get(`/projects/${ident}/flow/run`),
    /** machine-runnable chunk; it generates, opens gates and runs steps, never approves */
    advance: (ident: string, body?: Record<string, unknown>) =>
      post(`/projects/${ident}/flow/advance`, body ?? {}),
    /** human-only: choosing a venue resolves the JOURNAL_SELECTION gate under the caller's name */
    chooseTarget: (ident: string, body: Record<string, unknown>) =>
      post(`/projects/${ident}/flow/target`, body),
    /** human-only: an acknowledgement that the person read the ledger; verifies nothing */
    reviewEvidence: (ident: string, body: Record<string, unknown>) =>
      post(`/projects/${ident}/flow/evidence-review`, body),
  },
  jobs: {
    list: (ident: string) => get(`/projects/${ident}/jobs`),
    create: (ident: string, body: Record<string, unknown>) => post(`/projects/${ident}/jobs`, body),
    one: (jobId: number | string) => get(`/jobs/${jobId}`),
    /** human-only */
    enable: (jobId: number | string, body: Record<string, unknown>) => post(`/jobs/${jobId}/enable`, body),
    disable: (jobId: number | string, body?: Record<string, unknown>) => post(`/jobs/${jobId}/disable`, body ?? {}),
    runNow: (jobId: number | string, body?: Record<string, unknown>) => post(`/jobs/${jobId}/run-now`, body ?? {}),
    /** human-only */
    remove: (jobId: number | string, confirmCode: string) => del(`/jobs/${jobId}`, { confirm_code: confirmCode }),
    scheduler: () => get("/scheduler"),
    startScheduler: (body: Record<string, unknown>) => post("/scheduler/start", body),
    stopScheduler: (body: Record<string, unknown>) => post("/scheduler/stop", body),
    runDue: (body: Record<string, unknown>) => post("/scheduler/run-due", body),
  },
  approvals: {
    pending: (q?: Query) => get("/approvals", q),
    list: (ident: string, q?: Query) => get(`/projects/${ident}/approvals`, q),
    gates: () => get("/approvals/gates"),
    one: (approvalId: number | string) => get(`/approvals/${approvalId}`),
    request: (body: Record<string, unknown>) => post("/approvals", body),
    /** human-only: a gate decision must name a person */
    decide: (approvalId: number | string, body: Record<string, unknown>) =>
      post(`/approvals/${approvalId}/decision`, body),
  },
  library: {
    stats: (ident: string) => get(`/projects/${ident}/library/stats`),
    sources: (ident: string, q?: Query) => get(`/projects/${ident}/sources`, q),
    source: (sourceId: number | string) => get(`/library/${sourceId}`),
    papers: (ident: string, q?: Query) => get(`/projects/${ident}/papers`, q),
    search: (body: Record<string, unknown>) => post("/library/search", body),
    ingest: (body: Record<string, unknown>) => post("/library/ingest", body),
    upload: (form: FormData) => upload("/library/uploads", form),
    screen: (sourceId: number | string, body: Record<string, unknown>) =>
      post(`/library/${sourceId}/screening`, body),
    runScreening: (ident: string, body: Record<string, unknown>) =>
      post(`/projects/${ident}/screening/run`, body),
    mergeDuplicates: (body: Record<string, unknown>) => post("/library/duplicates/merge", body),
    network: (ident: string) => get(`/projects/${ident}/library/network`),
    duplicates: (ident: string) => get(`/projects/${ident}/library/duplicates`),
    fulltext: (ident: string, body: Record<string, unknown>) => post(`/projects/${ident}/fulltext`, body),
    documents: (ident: string) => get(`/projects/${ident}/documents`),
    documentSearch: (ident: string, q: Query) => get(`/projects/${ident}/document-search`, q),
  },
  legal: {
    authorities: (ident: string, q?: Query) => get(`/projects/${ident}/legal/authorities`, q),
    authority: (ident: string, code: string) => get(`/projects/${ident}/legal/authorities/${code}`),
    annotate: (ident: string, code: string, body: Record<string, unknown>) =>
      post(`/projects/${ident}/legal/authorities/${code}/note`, body),
    provisions: (ident: string, q?: Query) => get(`/projects/${ident}/legal/provisions`, q),
    provisionText: (ident: string, q: Query) => get(`/projects/${ident}/legal/provision-text`, q),
    cases: (ident: string, q?: Query) => get(`/projects/${ident}/legal/cases`, q),
    caseText: (ident: string, code: string) => get(`/projects/${ident}/legal/cases/${code}/text`),
    treatment: (ident: string) => get(`/projects/${ident}/legal/treatment`),
    conflicts: (ident: string) => get(`/projects/${ident}/legal/conflicts`),
    comparative: (ident: string) => get(`/projects/${ident}/legal/comparative`),
    comparativeDepth: (ident: string) => get(`/projects/${ident}/legal/comparative/depth`),
    unconfirmed: (ident: string) => get("/legal/unconfirmed", { project: ident }),
    documents: (ident: string) => get(`/projects/${ident}/legal/documents`),
  },
  evidence: {
    claims: (ident: string, q?: Query) => get(`/projects/${ident}/claims`, q),
    createClaim: (ident: string, body: Record<string, unknown>) => post(`/projects/${ident}/claims`, body),
    claim: (claimId: string) => get(`/claims/${claimId}`),
    updateClaim: (claimId: string, body: Record<string, unknown>) => patch(`/claims/${claimId}`, body),
    deleteClaim: (claimId: string, body: Record<string, unknown>) => del(`/claims/${claimId}`, body),
    addEvidence: (claimId: number | string, body: Record<string, unknown>) => post(`/claims/${claimId}/evidence`, body),
    detachEvidence: (claimId: number | string, evidenceId: number | string, actorName: string) =>
      del(`/claims/${claimId}/evidence/${evidenceId}`, { actor: actorName }),
    prereqs: (claimId: string) => get(`/claims/${claimId}/verification-prereqs`),
    /** human-only */
    verifyClaim: (claimId: string, body: Record<string, unknown>) => post(`/claims/${claimId}/verification`, body),
    /** human-only */
    verifySource: (sourceId: string, body: Record<string, unknown>) => post(`/sources/${sourceId}/verification`, body),
    verifyQuote: (body: Record<string, unknown>) => post("/evidence/verify-quote", body),
    ledger: (ident: string) => get("/evidence/ledger", { project: ident }),
    gaps: (ident: string) => get("/evidence/gaps", { project: ident }),
    exportLedger: (ident: string) => get("/evidence/export", { project: ident }),
  },
  analysis: {
    synthesis: (ident: string) => get(`/projects/${ident}/synthesis`),
    refreshSynthesis: (ident: string, body?: Record<string, unknown>) =>
      post(`/projects/${ident}/synthesis/refresh`, body ?? {}),
    synthesisMarkdown: (ident: string) => get(`/projects/${ident}/synthesis/markdown`),
    reviews: (ident: string) => get(`/projects/${ident}/reviews`),
    runPeerReview: (ident: string, body?: Record<string, unknown>) =>
      post(`/projects/${ident}/peer-review/run`, body ?? {}),
    agents: (ident: string) => get(`/projects/${ident}/agents`),
    modelLog: (ident: string, q?: Query) => get(`/projects/${ident}/model-log`, q),
    runAgent: (ident: string, name: string, body?: Record<string, unknown>) =>
      post(`/projects/${ident}/agents/${name}/run`, body ?? {}),
    runAllAgents: (ident: string, body?: Record<string, unknown>) =>
      post(`/projects/${ident}/agents/run-all`, body ?? {}),
  },
  originality: {
    list: (ident: string) => get(`/projects/${ident}/originality`),
    assess: (ident: string, body: Record<string, unknown>) => post(`/projects/${ident}/originality/assess`, body),
    overlap: (ident: string, q?: Query) => get(`/projects/${ident}/originality/overlap`, q),
    markdown: (ident: string, q: Query) => get(`/projects/${ident}/originality/markdown`, q),
    /** human-only */
    review: (ident: string, reportId: number | string, body: Record<string, unknown>) =>
      post(`/projects/${ident}/originality/${reportId}/review`, body),
  },
  manuscript: {
    current: (ident: string) => get(`/projects/${ident}/manuscript`),
    assemble: (ident: string, body: Record<string, unknown>) => post(`/projects/${ident}/manuscript/assemble`, body),
    integrity: (ident: string) => get(`/projects/${ident}/manuscript/integrity`),
    notes: (ident: string) => get(`/projects/${ident}/manuscript/notes`),
    export: (ident: string, q: Query) => get(`/projects/${ident}/manuscript/export`, q),
    exportBundle: (ident: string, body: Record<string, unknown>) =>
      post(`/projects/${ident}/manuscript/export-bundle`, body),
  },
  journals: {
    venues: (q?: Query) => get("/journals", q),
    record: (ident: string, body: Record<string, unknown>) => post(`/projects/${ident}/journals`, body),
    discover: (ident: string, q?: Query) => get(`/projects/${ident}/journals/discover`, q),
    shortlist: (ident: string, q?: Query) => get(`/projects/${ident}/journals/shortlist`, q),
    recommendation: (ident: string, q?: Query) => get(`/projects/${ident}/publication-recommendation`, q),
    legitimacy: (ident: string, journalId: number | string) =>
      get(`/projects/${ident}/journals/${journalId}/legitimacy`),
    assess: (ident: string, journalId: number | string, body: Record<string, unknown>) =>
      post(`/projects/${ident}/journals/${journalId}/assess`, body),
    /** human-only */
    verdict: (ident: string, journalId: number | string, body: Record<string, unknown>) =>
      patch(`/projects/${ident}/journals/${journalId}/verdict`, body),
    package: (ident: string, journalId: number | string, body?: Record<string, unknown>) =>
      post(`/projects/${ident}/journals/${journalId}/package`, body ?? {}),
    submit: (ident: string, journalId: number | string, body?: Record<string, unknown>) =>
      post(`/projects/${ident}/journals/${journalId}/submit`, body ?? {}),
    submissions: (ident: string) => get(`/projects/${ident}/submissions`),
    recordSubmission: (code: string, body: Record<string, unknown>) =>
      patch(`/journals/submissions/${code}/record`, body),
  },
  costs: {
    budget: (ident: string) => get(`/projects/${ident}/costs`),
    history: (ident: string) => get(`/projects/${ident}/costs/history`),
    apiCosts: (ident: string) => get(`/projects/${ident}/costs/api`),
    precheck: (ident: string) => get(`/projects/${ident}/costs/precheck`),
    summary: (ident: string) => get("/costs/summary", { project: ident }),
    /** human-declared expenditure only; the platform never writes a cost it did not observe */
    recordManual: (ident: string, body: Record<string, unknown>) => post(`/projects/${ident}/costs/manual`, body),
    setBudget: (ident: string, body: Record<string, unknown>) => post(`/projects/${ident}/costs/budget`, body),
  },
};

/** Save a served text artefact (markdown, CSV, BibTeX) to the operator's disk. */
export function saveText(filename: string, text: string, mediaType = "text/plain"): void {
  const blob = new Blob([text], { type: `${mediaType};charset=utf-8` });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}
