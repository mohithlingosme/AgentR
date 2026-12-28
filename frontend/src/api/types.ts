/**
 * Shapes returned by the FastAPI backend.
 *
 * These mirror `src/legalresearch/api/routes/*` as written: the routers build plain dict literals, so
 * there is no generated schema to lean on and this file is the contract the UI codes against. Three
 * conventions hold across the surface and are encoded below:
 *
 * * A list response is an envelope that always carries `status`, usually `project` and `count`, and a
 *   `note`/`guarantee` explaining what the numbers do not mean. Those strings are rendered, never
 *   paraphrased.
 * * A date written by the route-local `_iso()` helper is `""` when the column is NULL — an empty
 *   string, not `null`. Only `timeutils.iso()` and a few cost columns can be genuinely null, and those
 *   are marked `| null` here.
 * * `is_sample_data` distinguishes seeded demonstration rows from records actually captured; the UI
 *   must never present the former as discovered literature.
 */
import type { ActorKind } from "./client";

// ------------------------------------------------------------------ vocabulary

export type VerificationStatus =
  | "VERIFIED"
  | "PARTIALLY_VERIFIED"
  | "NOT_VERIFIED"
  | "INACCESSIBLE"
  | "CONTRADICTED"
  | (string & {});

export type ApprovalState =
  | "NOT_REQUIRED"
  | "PENDING"
  | "APPROVED"
  | "REJECTED"
  | "EXPIRED"
  | (string & {});

export type ApprovalGate =
  | "FINAL_THESIS"
  | "RESEARCH_PROTOCOL"
  | "TOPIC_SELECTION"
  | "ORIGINALITY_CONCLUSION"
  | "DISPUTED_INTERPRETATION_SETTLED"
  | "PRIMARY_AUTHORITY_REVIEW"
  | "RESEARCH_GAP_AND_CONTRIBUTION"
  | "HUMAN_SUBJECTS"
  | "FINAL_MANUSCRIPT"
  | "JOURNAL_SELECTION"
  | "CONTACT_EDITOR"
  | "SUBMIT_PAPER"
  | "MAKE_PAYMENT"
  | "SHARE_CONFIDENTIAL"
  | "PAID_API_SPEND"
  | "EXTERNAL_MODEL_UPLOAD"
  | (string & {});

export type TaskStatus =
  | "PENDING"
  | "RUNNING"
  | "WAITING_APPROVAL"
  | "COMPLETED"
  | "FAILED"
  | "BLOCKED"
  | "SKIPPED"
  | "BUDGET_HALTED"
  | "UNPLANNED"
  | (string & {});

export type TaskKind = "DETERMINISTIC" | "LLM_ANALYTICAL" | "HUMAN_APPROVAL" | "EXTERNAL_FETCH" | (string & {});

export type JobKind = "PIPELINE_RUN" | "LIBRARY_REFRESH" | "COST_REPORT" | (string & {});

export type JobRunStatus = "NOT_RUN" | "RUNNING" | "COMPLETED" | "BLOCKED" | "FAILED" | "SKIPPED" | (string & {});

export type TopicStatus = "PROPOSED" | "SHORTLISTED" | "APPROVED" | "REJECTED" | "DEFERRED" | (string & {});

export type SourceKind =
  | "PRIMARY_LEGAL_AUTHORITY"
  | "SCHOLARLY_PUBLICATION"
  | "OFFICIAL_POLICY_DOCUMENT"
  | "SECONDARY_COMMENTARY"
  | "RESEARCHER_CONCLUSION"
  | (string & {});

export type RetrievalAccess =
  | "FULL_TEXT_OPEN"
  | "FULL_TEXT_FREE_REGISTERED"
  | "METADATA_ONLY"
  | "PAYWALLED"
  | "INACCESSIBLE"
  | (string & {});

export type ProvenanceKind =
  | "AUTHOR_STATEMENT"
  | "OFFICIAL_TEXT"
  | "VERBATIM_QUOTE"
  | "AI_EXTRACTION"
  | "AI_INFERENCE"
  | "RESEARCHER_INPUT"
  | "METADATA_FIELD"
  | (string & {});

export type LegalStatus =
  | "IN_FORCE"
  | "NOT_YET_IN_FORCE"
  | "PARTIALLY_NOTIFIED"
  | "AMENDED"
  | "REPEALED"
  | "SUPERSEDED"
  | "UNDER_CHALLENGE"
  | "UNKNOWN"
  | (string & {});

export type AuthorityWeight =
  | "BINDING_SUPREME_COURT"
  | "BINDING_HIGH_COURT"
  | "PERSUASIVE_COORDINATE_BENCH"
  | "PERSUASIVE_OBITER"
  | "FOREIGN_BINDING"
  | "FOREIGN_PERSUASIVE"
  | "VOLUNTARY_GUIDANCE"
  | "COMMENTARY_ONLY"
  | "UNKNOWN"
  | (string & {});

export type JudicialTreatment =
  | "GOOD_LAW"
  | "FOLLOWED"
  | "DISTINGUISHED"
  | "PER_INCURIAM"
  | "OVERRULED"
  | "REFERRED_TO_LARGER_BENCH"
  | "UNCONSIDERED"
  | "UNKNOWN"
  | (string & {});

export type CostClass = "FREE" | "FREE_KEY_REQUIRED" | "OPTIONAL_PAID" | "PAID" | "HUMAN" | "LOCAL" | (string & {});

export type OriginalityFinding =
  | "STRONGLY_DIFFERENTIATED"
  | "DIFFERENTIATED_WITH_QUALIFICATIONS"
  | "PARTIALLY_OVERLAPPING"
  | "SUBSTANTIALLY_DUPLICATED"
  | "INSUFFICIENT_EVIDENCE"
  | (string & {});

/**
 * Whether the claimed gap survives the search — a different question from the proximity grade above,
 * so a project can read "strongly differentiated" and still be `UNCERTAIN` here. There is
 * deliberately no "novelty confirmed": `SUPPORTED` stays provisional until a named human settles the
 * ORIGINALITY_CONCLUSION gate.
 */
export type NoveltyClass = "SUPPORTED" | "PROBABLE" | "UNCERTAIN" | "PRE_EMPTED" | "NO_GAP" | (string & {});

/** The five ingredients LRAI-PRD-007 says a gap needs, as the engine measured them on record. */
export interface NoveltyBasis {
  charter?: string;
  reason?: string;
  legs?: Record<string, boolean>;
  missing_legs?: string[];
  measured?: Record<string, unknown>;
  provisional_until?: string;
}

// -------------------------------------------------------------------- envelope

export interface ApiErrorBody {
  code: string;
  message: string;
  kind: string;
  request_id: string;
  method?: string;
  path?: string;
  headers?: Record<string, string> | null;
  fields?: unknown;
  note?: string;
  [key: string]: unknown;
}

export interface ErrorEnvelope {
  error: ApiErrorBody;
}

export interface Envelope {
  status?: string;
  /**
   * Usually the project code, but `/projects/{ident}/overview` answers with the project row itself, so
   * this stays untyped here and is declared precisely on the views that use it.
   */
  note?: string;
  guarantee?: string;
  [key: string]: unknown;
}

export interface ActorPreferences {
  name: string;
  kind: ActorKind;
}

// ------------------------------------------------------------------- system.py

export interface Health extends Envelope {
  status: "ok" | "degraded" | (string & {});
  service: string;
  version: string;
  request_id: string;
  database: { reachable: boolean; dialect: string; error: string };
  fts: { available: boolean; fallback: string };
  offline_mode: boolean;
  network: { allowed_globally: boolean; allow_paid_apis: boolean; reason_when_blocked: string };
  counts: { projects: number; pending_approvals: number };
  guarantees: string[];
}

export interface CapabilityProviderRow {
  id: string;
  label: string;
  enabled: boolean;
  cost_class: CostClass;
  capabilities: string[];
  requires_key: boolean;
  key_configured: boolean;
  note: string;
  min_interval_ms?: number;
  offline_mode?: boolean;
}

export interface CapabilityBudgetRow {
  project_id: number;
  code: string;
  title: string;
  currency: string;
  budget_max_inr: number;
  spent_inr: number;
  committed_inr: number;
  estimated_inr: number;
  remaining_inr: number;
  paid_api_budget_inr: number;
  paid_api_spent_inr: number;
  paid_api_remaining_inr: number;
  paid_apis_enabled: boolean;
  zero_budget: boolean;
}

/** `GET /system/capabilities` — a read-only snapshot; no provider request and no spending. */
export interface CapabilitiesView extends Envelope {
  read_only: boolean;
  generated_at: string;
  network: { offline_mode: boolean; allow_paid_apis: boolean };
  providers: {
    count: number;
    enabled: string[];
    assertion: string;
    credential_values_included: boolean;
    providers: CapabilityProviderRow[];
  };
  budget: {
    defaults: {
      project_budget_inr: number;
      paid_api_budget_inr: number;
      max_single_paid_call_inr: number;
      spend_warning_threshold: number;
      require_approval_for_any_paid_call: boolean;
    };
    network: { offline_mode: boolean; allow_paid_apis: boolean };
    project_count: number;
    truncated: boolean;
    zero_budget_projects: number;
    projects: CapabilityBudgetRow[];
    note: string;
  };
  environment: {
    status: string;
    config_file?: string;
    config_exists?: boolean;
    setting_count?: number;
    group_count?: number;
    groups?: string[];
    restart_required?: boolean;
    pending?: string[];
    invalid?: string[];
    message?: string;
    values_included: boolean;
    secrets_exposed: boolean;
    note?: string;
  };
  backups: {
    count: number;
    healthy: boolean;
    age_hours?: number | null;
    retention?: number;
    latest?: string | null;
    how: string;
    note: string;
  };
  note: string;
}

export interface SettingsView extends Envelope {
  redaction: string;
  budget: {
    default_project_budget_inr: number;
    default_paid_api_budget_inr: number;
    max_single_paid_call_inr: number;
    spend_warning_threshold: number;
    require_approval_for_any_paid_call: boolean;
  };
  network: { offline_mode: boolean; allow_paid_apis: boolean; max_requests_per_run: number };
  text_to_llm: {
    backend: LlmBackend;
    model: string;
    base_url: string;
    timeout_seconds: number;
    max_output_tokens: number;
    temperature: number;
    auto_run_llm_tasks: boolean;
    allow_manuscript_text_to_external_llm: boolean;
    allow_confidential_source_to_external_llm?: boolean;
    /** Operator asserts the hosted endpoint is on a no-cost tier; unknown on older backends. */
    openai_compatible_free_tier?: boolean;
  };
  uploads: { upload_max_mb: number; allow_upload_extensions: string[] };
  security: {
    api_require_key: boolean;
    api_access_key: string;
    database_path: string;
    export_dir: string;
  };
  audit_retention_days: number;
  paid_providers_enabled: string[];
  flags: Record<string, unknown>;
}

export interface DataTransferCategory {
  id: string;
  label: string;
  description: string;
  approval_gate: string;
  global_switch: string;
  global_switch_enabled: boolean;
  default: string;
  approval: {
    state: string;
    approval_version: string | null;
    approval_id: number | null;
    decided_by: string;
    decided_at: string | null;
    expires_at: string | null;
    scope: Record<string, unknown> | null;
    valid_for_this_destination: boolean;
  };
}

export interface DataTransferView extends Envelope {
  local_by_default: boolean;
  destination: {
    backend: string;
    base_url: string;
    host: string;
    model: string;
    external: boolean;
    destination_id: string;
  };
  data_categories: DataTransferCategory[];
  purpose: string;
  terms: { external: boolean; retention: string; training: string; known: boolean };
  restricted_document_count: number;
  approval_rule: string;
  note?: string;
}

export interface ProviderRow extends Record<string, unknown> {
  id: string;
  label: string;
  enabled: boolean;
  cost_class: CostClass;
  capabilities: string[];
  requires_key: boolean;
  key_configured: boolean;
  note: string;
  homepage: string;
  docs_url: string;
  terms_url: string;
  offline_mode: boolean;
  min_interval_ms: number;
}

export interface ProvidersView extends Envelope {
  offline_mode: boolean;
  paid_apis_allowed: boolean;
  assertion: string;
  providers: ProviderRow[];
  enabled: string[];
}

/** `LRP_LLM_BACKEND`. `none` means deterministic processing only, and the UI says so. */
export type LlmBackend = "none" | "ollama" | "openai_compatible" | (string & {});

/**
 * `GET /system/model` — what the local runtime answered when the page asked it.
 *
 * Three separate states, deliberately unmerged: a backend can be configured while the runtime is
 * down, and the runtime can be up while the configured model is absent. Reporting either of those
 * as "ready" is the failure this view exists to prevent.
 */
export interface ModelStatusView extends Envelope {
  status: "reachable" | "model_missing" | "unreachable" | "not_tested" | (string & {});
  configured: {
    backend: LlmBackend;
    available: boolean;
    model: string;
    base_url: string;
    external: boolean;
    free_tier?: boolean;
    timeout_seconds: number;
    auto_run: boolean;
    reason: string;
    how_to_enable: string;
  };
  listing: {
    tested: boolean;
    reachable: boolean | null;
    models: string[];
    configured: string;
    configured_present: boolean | null;
    note?: string;
    error?: string;
    pull_command?: string;
  };
  inference_possible: boolean;
  request_tested: boolean;
  fix: string;
  deeper_check: string;
}

/** `GET /projects/sample/exists` — read-only, so the workbench can offer to open rather than copy. */
export interface SampleStateView extends Envelope {
  code: string;
  title: string;
  dataset_version: string;
  exists: boolean;
  is_sample_data: boolean;
  warning: string;
  project: ProjectRow | null;
  planned_tasks: number;
  resume_read: string | null;
  budget_note: string;
}

/** `POST /projects/sample` — the existing idempotent seeder, gated on a named human and the code. */
export interface SampleSeedView extends Envelope {
  status: "created" | "reseeded" | "already_present" | (string & {});
  code: string;
  project: ProjectDetail;
  counts: {
    research_questions: number;
    library_records: number;
    legal_authorities: number;
    claims: number;
    evidence_links: number;
    manuscript_sections: number;
    journal_candidates: number;
    cost_entries: number;
    pending_gates: number;
    workflow_steps_planned: number;
  };
  seed?: {
    dataset_version: string;
    forced: boolean;
    network_requests_made: number;
    verified_authorities: number;
    verified_claims: number;
    submissions: number;
    workflow: { planned: boolean; steps?: number; tasks?: number; executed?: boolean; error?: string };
  };
  warning: string;
  requested_by?: string;
  budget_note: string;
  note: string;
}

export interface StatsProjectRow {
  project_id: number;
  code: string;
  title: string;
  current_stage: string;
  thesis_state: string;
  /** `str()` of a float on this endpoint, unlike `ProjectRow.publication_readiness`. */
  publication_readiness: string;
  budget: {
    max_inr: number;
    spent_inr: number;
    remaining_inr: number;
    paid_api_budget_inr: number;
    paid_api_approved: boolean;
  };
  library: LibraryStats;
  pending_approvals: number;
}

export interface Stats extends Envelope {
  database: { tables: string[]; table_count: number; size_bytes: number; size_mb: number };
  offline_mode: boolean;
  project_count: number;
  projects: StatsProjectRow[];
}

export interface SchemaView extends Envelope {
  current_version: number;
  head_version: number;
  applied: { version: number; name: string; summary: string; checksum: string; applied_at: string }[];
  pending: { version: number; name: string; summary: string }[];
  modified_steps: string[];
  missing_columns: Record<string, string[]>;
  missing_indexes: Record<string, string[]>;
  drift: { missing_tables: string[]; missing_columns: Record<string, string[]>; missing_indexes: Record<string, string[]>; note: string };
  up_to_date: boolean;
  policy: string;
  table_count: number;
  tables: string[];
  how_to_apply: string;
  startup_behaviour: string;
}

// ---------------------------------------------------------------------- projects

export interface ProjectRow extends Envelope {
  id: number;
  code: string;
  title: string;
  jurisdiction: string;
  comparator_jurisdictions: string[];
  status: string;
  current_stage: string;
  /**
   * The stage spelled out as the version token a stage write names back, plus the `If-Match` form of
   * the same value. The server owns the workflow position; these two fields are how a client proves it
   * moved from what it read rather than over a step the pipeline took in the meantime.
   */
  stage_version: string;
  etag: string;
  thesis_state: string;
  publication_readiness: number;
  budget_max_inr: number;
  budget_spent_inr: number;
  budget_remaining_inr: number;
  paid_api_budget_inr: number;
  paid_api_approved: boolean;
  allow_network: boolean;
  /**
   * The stored sample-data marker. Every banner in the workbench reads this rather than remembering
   * which button opened the project, so a synthetic record cannot be displayed as a live one.
   */
  is_sample_data: boolean;
  cut_off_date: string;
  updated_at: string;
}

export interface ProjectDetail extends ProjectRow {
  research_problem: string | null;
  abstract: string | null;

  keywords: string[] | null;
  thesis_statement: string | null;
  settings_overrides: Record<string, unknown>;
  guarantees: string[];
}

/**
 * The row every tab receives from the workspace header. The overview endpoint answers with
 * `ProjectRow`, so this is that same shape under the name the tabs use.
 */
export type ProjectSummary = ProjectRow;

export interface GateSummaryRow {
  id: number;
  gate: ApprovalGate;
  title: string;
  state: ApprovalState;
  estimated_cost_inr: number;
  requested_by: string;
  created_at: string;
}

export interface ProjectOverview extends Envelope {
  status: string;
  project: ProjectRow;
  stage: { current: string; index: number; stages: string[] };
  thesis: { statement: string | null; state: string; settled_only_by_human: boolean; gate: ApprovalGate };
  publication_readiness: number;
  counts: Record<string, number>;
  source_verification_breakdown: Record<string, number>;
  budget: BudgetSummary;
  pending_approvals: GateSummaryRow[];
  pending_approval_count: number;
  last_run: {
    id: number;
    name: string;
    status: string;
    current_stage: string;
    started_at: string | null;
    finished_at: string | null;
  } | null;
  network: string;
}

// --------------------------------------------------------------------- planning

export interface TopicRow extends Record<string, unknown> {
  id: number;
  code: string;
  working_title: string;
  problem_statement: string;
  friction_type: string;
  origin: string;
  jurisdiction: string;
  comparator_jurisdictions: string[];
  draft_questions: string[];
  interdisciplinary_links: string[];
  scores: Record<string, number>;
  composite: number;
  rank: number;
  basis: string[];
  limitations: string[];
  status: TopicStatus;
  decided_by: string;
  decided_at: string;
  decision_note: string;
  promoted_question_id: number | null;
  model_used: string;
  generation_note: string;
  generated_at: string;
  is_sample_data: boolean;
}

export interface TopicsView extends Envelope {
  count: number;
  statuses_allowed: TopicStatus[];
  rubric: Record<string, number>;
  rubric_note: string;
  floor: number;
  tally: Record<string, number>;
  topics: TopicRow[];
}

export interface ProtocolField {
  label: string;
  value: string | null;
  state: "derived" | "needs_input" | "human_written" | (string & {});
  basis: string[];
  why_empty: string;
}

export interface ProtocolRow extends Record<string, unknown> {
  id: number;
  code: string;
  version: number;
  title: string;
  state: string;
  is_current: boolean;
  field_order: string[];
  field_labels: Record<string, string>;
  fields: Record<string, ProtocolField>;
  filled: number;
  missing_fields: string[];
  source_records: string[];
  generated_by: string;
  edited_by: string | null;
  edited_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
  decision_note: string;
  limitations: string[];
  gate: ApprovalGate;
  settled_only_by_human: boolean;
  is_sample_data: boolean;
  note: string;
}

export interface ProtocolHistoryRow {
  id: number;
  code: string;
  version: number;
  state: string;
  is_current: boolean;
  generated_by: string;
  edited_by: string | null;
  approved_by: string | null;
  missing_fields: string[];
  updated_at: string;
}

export interface ProtocolView extends Envelope {
  status: "ok" | "none";
  field_order?: string[];
  field_labels?: Record<string, string>;
  protocol: ProtocolRow | null;
  versions?: ProtocolHistoryRow[];
  how_to_start?: string;
}

export interface PlanningSummary extends Envelope {
  topics: { count: number; by_status: Record<string, number>; floor: number; floor_met: boolean };
  protocol: { code: string; version: number; state: string; missing_fields: string[]; fields_total: number } | null;
  questions: { count: number; by_status: Record<string, number> };
}

// ------------------------------------------------------------------- questions

export interface QuestionRow extends Record<string, unknown> {
  id: number;
  code: string;
  question: string;
  question_type: string;
  rationale: string | null;
  jurisdiction: string;
  methodology_hint: string;
  priority: number;
  status: string;
  answer_summary: string | null;
  answer_state: string;
  linked_authority_ids: number[];
  linked_claim_ids: number[];
  created_at: string;
  updated_at: string;
}

export interface QuestionsView extends Envelope {
  count: number;
  question_types_allowed?: string[];
  types?: string[];
  statuses?: string[];
  questions: QuestionRow[];
}

export interface CompetingWorkEntry {
  citation: string;
  relation: string;
  why: string;
  locator: string;
  source_code: string;
  recorded_by: string;
  actor_kind: string;
}

export interface GapRow extends Record<string, unknown> {
  id: number;
  code: string;
  title: string;
  description: string;
  gap_type: string;
  evidence_basis: string[];
  supporting_claim_ids: number[];
  /** either a bare citation typed in the gap register or a structured entry from the API */
  competing_work: (string | CompetingWorkEntry)[];
  confidence: number;
  confidence_rationale: string;
  addressed_by_question: string;
  unresolved: boolean;
  status: string;
  created_by: string;
  requires_human_review: boolean;
  notes: string;
  is_sample_data: boolean;
  created_at: string;
}

export interface GapsView extends Envelope {
  count: number;
  gaps: GapRow[];
}

// -------------------------------------------------------------------- pipeline

export interface StepRow extends Record<string, unknown> {
  code: string;
  name: string;
  kind: TaskKind;
  stage: string;
  agent: string;
  provider: string;
  cost_class: CostClass;
  handler: string;
  depends_on: string[];
  requires_approval: boolean;
  optional: boolean;
  description: string;
  approval_gate?: ApprovalGate | null;
  gate?: ApprovalGate | "";
  task_id?: number;
  status: TaskStatus;
  attempts: number;
  max_attempts?: number;
  error: string;
  approval_id: number | null;
  actual_cost_inr: number;
  estimated_cost_inr?: number;
  headline: string;
  started_at: string;
  finished_at: string;
}

export interface PipelineView extends Envelope {
  workflow: string;
  steps_total: number;
  status_tally: Record<string, number>;
  waiting_approval: string[];
  blocked: string[];
  gates: unknown[];
  last_run: ProjectOverview["last_run"];
  steps: StepRow[];
}

export interface TaskRow extends Record<string, unknown> {
  id: number;
  code: string;
  name: string;
  stage: string;
  kind: TaskKind;
  agent: string;
  provider: string;
  cost_class: CostClass;
  status: TaskStatus;
  attempts: number;
  max_attempts: number;
  depends_on: string[];
  requires_approval: boolean;
  gate: string;
  approval_id: number | null;
  resumable: boolean;
  estimated_cost_inr: number;
  actual_cost_inr: number;
  headline: string;
  error: string;
  started_at: string;
  finished_at: string;
  notes: string;
}

export interface TasksView extends Envelope {
  count: number;
  kinds: Record<string, number>;
  tasks: TaskRow[];
}

export interface RunRow extends Record<string, unknown> {
  id: number;
  project_id?: number;
  name: string;
  status: string;
  current_stage: string;
  started_at: string;
  finished_at: string;
  completed_stages?: string[];
  error?: string;
  summary?: EngineSummary;
}

export interface RunsView extends Envelope {
  count: number;
  runs: RunRow[];
}

export interface EngineSummary extends Record<string, unknown> {
  run: string;
  run_id: number | null;
  run_status: string;
  steps_total: number;
  steps_done: number;
  stop_reason: string;
  blocked: string[] | boolean;
  notes: string[];
  steps: {
    code: string;
    name: string;
    stage: string;
    kind: TaskKind;
    status: TaskStatus;
    attempts: number;
    agent: string;
    error: string;
    waiting: boolean;
    headline: string;
    llm_fallback: boolean;
  }[];
}

export interface CheckpointsView extends Envelope {
  count: number;
  checkpoints: {
    id: number;
    scope: string;
    key: string;
    version: number;
    is_current: boolean;
    updated_at: string;
    payload: Record<string, unknown>;
  }[];
}

// ------------------------------------------------------------------------ jobs

export interface JobRow extends Record<string, unknown> {
  id: number;
  code: string;
  name: string;
  kind: JobKind;
  label: string;
  project_id: number | null;
  project: string | null;
  enabled: boolean;
  schedule_type: "interval" | "cron" | "once" | (string & {});
  interval_minutes: number | null;
  cron: string;
  run_at: string;
  next_run_at: string;
  runs_count: number;
  max_runs: number | null;
  exhausted: boolean;
  last_run_at: string;
  last_status: JobRunStatus | null;
  last_error: string;
  last_run_id: number | null;
  payload: Record<string, unknown>;
  created_by: string;
  created_by_kind: string;
  history: { attempted_at: string; status: JobRunStatus; detail: string }[];
  does: string;
  never: string;
  payload_keys: string[];
}

export interface JobsView extends Envelope {
  count: number;
  jobs: JobRow[];
  kinds: Record<string, number>;
  scheduler: SchedulerState;
  due_now: number;
}

export interface SchedulerState extends Envelope {
  library_installed: boolean;
  library_version: string;
  switch: string;
  switch_value: boolean;
  running: boolean;
  enabled_jobs: number | null;
  fallback: string;
  how_to_enable?: string;
}

// ------------------------------------------------------------------- approvals

export interface GateRow extends Record<string, unknown> {
  id: number;
  project_id: number | null;
  project: string;
  gate: ApprovalGate;
  title: string;
  detail: string;
  subject_type: string;
  subject_id: string;
  state: ApprovalState;
  state_version?: string;
  subject_version?: string;
  scope?: Record<string, unknown>;
  consumed_at?: string;
  requested_by: string;
  decided_by_user_id: string | null;
  decided_at: string;
  decision_note: string;
  estimated_cost_inr: number;
  expires_at: string;
  task_id: number | null;
  created_at: string;
  payload: Record<string, unknown>;
  performs_gated_action: false;
  effect_of_approving: string;
  does_not_do: string;
  blocking_step_codes?: string[];
}

export interface ApprovalsView extends Envelope {
  count: number;
  decidable_by?: string;
  pending_count?: number;
  workflow_stages?: { gate: ApprovalGate; unlocks?: string; does_not?: string }[];
  approvals: GateRow[];
}

/** `GET /approvals` answers with the same shape, spanning every project. */
export type PendingApprovals = ApprovalsView;

export interface GatesCatalog extends Envelope {  gates: { gate: ApprovalGate; unlocks: string; does_not: string }[];
}

// --------------------------------------------------------------------- library

export interface LibraryStats extends Record<string, unknown> {
  sources: number;
  by_kind: Record<string, number>;
  papers: number;
  screened: number;
  verified_sources: number;
  full_text_extracted: number;
  open_access: number;
}

export interface SourceRow extends Record<string, unknown> {
  id: number;
  code: string;
  kind: SourceKind;
  source_type: string;
  provider: string;
  provider_record_id: string;
  title: string;
  authors: string[];
  year: number | null;
  published_on: string;
  venue: string;
  doi: string | null;
  source_url: string;
  url: string;
  landing_url: string;
  fulltext_url: string;
  full_text_status: string;
  access: RetrievalAccess;
  language: string;
  jurisdiction: string;
  peer_reviewed: boolean | null;
  peer_review_basis: string;
  paywall_note: string;
  citation_count: number | null;
  relevance_score: number;
  verification_status: VerificationStatus;
  reviewer_status: string;
  verified_by: string | null;
  verified_at: string;
  verification_note: string;
  is_sample_data: boolean;
  document_ids: number[];
  evidence_count: number;
  updated_at: string;
  abstract?: string | null;
  paper?: PaperRow;
}

export interface PaperRow extends Record<string, unknown> {
  id: number;
  source_id: number;
  screening_status: string;
  screening_decision: string;
  screening_reason: string | null;
  relevance_score: number;
  relevance_rationale: string | null;
  included_in_review: boolean;
  research_question: string | null;
  methodology: string;
  methodology_note: string | null;
  main_arguments: string[];
  findings: string | null;
  limitations: string | null;
  research_gap_stated: string | null;
  legal_authorities_cited: string[];
  subject_area: string | null;
  contribution_summary: string | null;
  overlap_notes: string | null;
  originality_status: string;
  overlap_score: number;
  extraction_status: string;
  extracted_by: string;
  is_sample_data: boolean;
  volume: string | null;
  issue: string | null;
  first_page: string | null;
  last_page: string | null;
  publisher: string | null;
  analysis_provenance: Record<string, unknown>;
  machine_derived: boolean;
}

export interface SourcesView extends Envelope {
  count: number;
  filters: Record<string, string>;
  vocabularies: Record<string, string[]>;
  sources: SourceRow[];
}

export interface PapersView extends Envelope {
  count: number;
  papers: { source: SourceRow; paper: PaperRow }[];
}

export interface LibraryStatsView extends Envelope {
  library: LibraryStats;
  documents: {
    project_id: number;
    by_status: Record<string, { documents: number; bytes: number; words: number }>;
    documents: number;
    bytes: number;
    words: number;
    chunks: number;
    ocr_recommended: number;
  };
  needs_attention: {
    document_id: number;
    filename: string;
    status: string;
    quality: string;
    ocr_recommended: boolean;
    encrypted: boolean;
    error: string;
  }[];
}

export interface DocumentRow extends Record<string, unknown> {
  id: number;
  source_id: number | null;
  filename: string;
  extension: string;
  size_bytes: number;
  sha256: string;
  extraction_status: string;
  extraction_error: string;
  text_quality: string;
  ocr_recommended: boolean;
  page_count: number | null;
  word_count: number | null;
  origin: string;
  provenance: string;
  is_confidential: boolean;
  external_upload_allowed: boolean;
  created_at: string;
}

export interface DocumentsView extends Envelope {
  count: number;
  documents: DocumentRow[];
  stats?: Record<string, unknown>;
}

export interface DuplicatesView extends Envelope {
  threshold: number;
  count: number;
  candidate_pairs: { reason: string; a: string; b: string; similarity: number; title_a: string; title_b: string }[];
  flagged_on_ingest: { code: string; title: string; possible_duplicate_of: string }[];
}

export interface NetworkView extends Envelope {
  network: {
    nodes: {
      code: string;
      title: string;
      year: number | null;
      venue: string;
      doi: string | null;
      in_library: boolean;
      local_cited_by: number;
      external_citations: number;
      pagerank: number;
      betweenness: number;
    }[];
    edges: number;
    unresolved_edges: number;
    unresolved_references: number;
    components: number;
    isolated: string[];
    foundational: unknown[];
    most_cited_local: unknown[];
    bridges: unknown[];
    clusters: { size: number; themes_hint: string[]; members: string[] }[];
    notes: string[];
  };
  retrieval_targets: { doi: string; title: string; year: number | null; cited_by: number; valid_doi: boolean }[];
}

export interface DiscoveryReport extends Record<string, unknown> {
  status: string;
  queries: number;
  providers: number;
  attempted_this_call: number;
  already_done: number;
  new: number;
  duplicates: number;
  possible_duplicates: number;
  errors: number;
  outcomes: {
    provider: string;
    query: string;
    status: string;
    returned: number;
    new: number;
    duplicates: number;
    possible_duplicates: number;
    detail: string;
  }[];
  library: LibraryStats;
  resumable: boolean;
}

// ----------------------------------------------------------------------- legal

export interface AuthorityRow extends Record<string, unknown> {
  id?: number;
  code: string;
  citation: string;
  full_citation?: string;
  jurisdiction: string;
  issuer: string;
  instrument_year: number | null;
  act_no?: string;
  kind: string;
  source_type: string;
  is_primary: boolean;
  is_voluntary_guidance: boolean;
  binding_weight: AuthorityWeight;
  legal_status: LegalStatus;
  official_url: string;
  source_url: string;
  gazette_ref?: string;
  provider?: string;
  provision_count?: number;
  provisions?: string[];
  text_captured?: boolean;
  verification_status: VerificationStatus;
  verified_by?: string | null;
  disputed_interpretation?: boolean;
  conflict_ids?: number[];
  may_be_cited_as_binding?: boolean;
  is_sample_data: boolean;
  classification_note?: string;
  notes?: string;
}

export interface ProvisionRow extends Record<string, unknown> {
  id: number;
  authority_id: number;
  provision_ref: string;
  heading: string;
  locator: string;
  page: number | null;
  paragraph_no: string;
  url: string;
  is_current: boolean;
  repealed: boolean;
  replaced_by: string;
  equivalent_provision: string;
  amendment_note: string;
  interpretation: string;
  provenance: ProvenanceKind;
  machine_derived: boolean;
  verification_status: VerificationStatus;
  text_captured: boolean;
  char_count: number;
  is_sample_data: boolean;
  text?: string;
}

export interface CaseRow extends Record<string, unknown> {
  id?: number;
  authority_id?: number | null;
  code: string;
  case_name: string;
  neutral_citation: string;
  indian_citations: string[];
  court: string;
  court_level: string;
  bench_strength: string;
  judges?: string[];
  decided_on: string;
  issues?: string[];
  facts_summary?: string;
  ratio_decidendi: string;
  ratio_analysed?: boolean;
  obiter_dicta?: string[];
  holdings?: string[];
  outcome: string;
  provisions_discussed?: string[];
  judicial_treatment: JudicialTreatment;
  followed_by?: string[];
  distinguished_by?: string[];
  overruled_by?: string[];
  treated_as_good_law?: boolean | null;
  binding_weight: AuthorityWeight;
  hierarchy_rank?: number | null;
  analysis_source?: "text" | "metadata_only" | string;
  source_url: string;
  full_text_available: boolean;
  verification_status: VerificationStatus;
  authority_verification_status?: VerificationStatus;
  conflict_note?: string;
  is_sample_data: boolean;
  notes?: string;
}

export interface ComparativeRow extends Record<string, unknown> {
  code: string;
  jurisdiction: string;
  instrument: string;
  topic: string;
  functional_equivalent: string;
  selection_rationale: string;
  legal_principles: string[];
  divergences: string[];
  convergences: string[];
  remedies: string;
  enforceability: string;
  institutional_structure: string;
  transferability_score: number;
  transferability_rationale: string;
  official_url: string;
  caveat?: string;
  verification_status: VerificationStatus;
  binding_in_india: false;
  is_sample_data: boolean;
  depth?: DepthReport;
}

export interface DepthReport {
  code: string;
  jurisdiction: string;
  depth_score: number;
  components: Record<string, number>;
  verdict: string;
  gaps: string[];
  assessment: string;
}

export interface LegalList<T> extends Envelope {
  count: number;
  rows: T[];
}

export interface AuthoritiesView extends Envelope {
  count: number;
  authorities: AuthorityRow[];
  legal_statuses?: string[];
  binding_weights?: string[];
}

export interface AuthorityDetailView extends Envelope {
  authority: AuthorityRow & {
    source?: { code: string; provider: string; full_text_status: string; verification_status: string; url: string } | null;
    provisions?: ProvisionRow[];
    case?: CaseRow | null;
  };
}

export interface ProvisionConflict {
  instrument_family: string;
  provision: string;
  positions: {
    authority: string;
    instrument: string;
    provision: string;
    position: string;
    verification_status: VerificationStatus;
  }[];
  signal: string;
  needs_human_resolution: boolean;
  may_be_stated_as_settled: boolean;
  [key: string]: unknown;
}

/** `GET /projects/{ident}/legal/conflicts` — three lists, one per kind of disagreement. */
export interface ConflictsView extends Envelope {
  statutory_conflicts: ProvisionConflict[];
  disputed_authorities: {
    code: string;
    instrument: string;
    jurisdiction: string;
    official_url: string;
    disputed_note: string;
    conflicting_authority_ids: number[];
    may_be_stated_as_settled: false;
    approval_gate: ApprovalGate;
  }[];
  case_conflicts: {
    provision_conflicts: ProvisionConflict[];
    recorded_negative_treatment: {
      case: string;
      case_name: string;
      treatment: string;
      overruled_by: string[];
      official_url: string;
      verification_status: VerificationStatus;
    }[];
    reading: string;
    requires_human_resolution: boolean;
  };
}

export interface UnconfirmedView extends Envelope {
  count: number;
  unconfirmed: { code: string; citation: string; why: string[]; may_be_cited_as_binding: false }[];
}

export interface CasesView extends Envelope {
  count: number;
  cases: CaseRow[];
}

export interface TreatmentCase {
  code: string;
  case_name: string;
  court: string;
  bench_strength: string;
  decided_on: string;
  judicial_treatment: string;
  binding_weight: string;
  verification_status: VerificationStatus;
  source_url: string;
  analysis_source: string;
  followed_by: string[];
  distinguished_by: string[];
  overruled_by: string[];
  treated_as_good_law: boolean | null;
}

export interface TreatmentView extends Envelope {
  count: number;
  treatments: string[];
  treatment_tally: Record<string, number>;
  court_hierarchy: Record<string, { level: string; weight: string; rank: number }>;
  cases: TreatmentCase[];
}

export interface ComparativeView extends Envelope {
  count: number;
  analyses: ComparativeRow[];
}

// --------------------------------------------------------------------- evidence

export interface SupportSummary extends Record<string, unknown> {
  supporting: number;
  contradicting: number;
  contextual: number;
  primary_legal: number;
  scholarly: number;
  policy: number;
  commentary: number;
  has_pinpoint_support: boolean;
  verbatim_backed: boolean;
  quotable: boolean;
  reasons: string[];
}

export interface ClaimRow extends Record<string, unknown> {
  id: number;
  code: string;
  claim_text: string;
  claim_type: string;
  expected_source_kind: string;
  jurisdiction: string;
  statute_ref: string;
  case_ref: string;
  importance: "CORE" | "SUPPORTING" | "MINOR" | (string & {});
  question_code: string;
  thesis_link: string;
  verification_status: VerificationStatus;
  verification_version?: string;
  etag?: string;
  reviewer_status: string;
  needs_pinpoint: boolean;
  disputed: boolean;
  settled_by_approval: boolean;
  risk_note: string;
  provenance: ProvenanceKind;
  machine_derived: boolean;
  created_by: string;
  is_sample_data: boolean;
  manuscript_refs: string[];
  evidence_count: number;
  last_evidence_change_at: string;
  updated_at: string;
  support?: SupportSummary | null;
}

export interface ClaimsView extends Envelope {
  count: number;
  verification_statuses: VerificationStatus[];
  importance: string[];
  claim_types: string[];
  claims: ClaimRow[];
}

export interface EvidenceRow extends Record<string, unknown> {
  id: number;
  claim_id: number;
  source_id: number;
  source_code: string;
  source_kind: SourceKind;
  title: string;
  relation: "SUPPORTS" | "CONTRADICTS" | "CONTEXTUALISES" | "DISTINGUISHES" | (string & {});
  pinpoint: string;
  locator: string;
  section_ref: string;
  paragraph: string;
  page: number | null;
  quote_text: string;
  quote_provenance: ProvenanceKind;
  url: string;
  source_url: string;
  doi: string | null;
  published_or_notified_on: string;
  legal_status: LegalStatus;
  verification_status: VerificationStatus;
  reviewer_status: string;
  confidence: number;
  added_by: string;
  is_sample_data: boolean;
  note: string;
  added_at: string;
}

export interface LedgerRow extends Record<string, unknown> {
  claim_id: string;
  claim_text: string;
  claim_type: string;
  jurisdiction: string;
  statute_ref: string;
  case_ref: string;
  source_code: string;
  source_kind: SourceKind;
  source_type: string;
  relation: string;
  title: string;
  authors: string;
  year: string;
  doi: string;
  url: string;
  pinpoint: string;
  locator: string;
  quote_provenance: ProvenanceKind;
  published_or_notified_on: string;
  legal_status: LegalStatus;
  claim_verification_status: VerificationStatus;
  evidence_verification_status: VerificationStatus;
  reviewer_status: string;
  needs_pinpoint: boolean;
  supporting_count: number;
  contradicting_count: number;
  quotable: boolean;
  created_by: string;
  notes: string;
}

export interface LedgerView extends Envelope {
  columns: string[];
  count: number;
  tally: {
    verified_claims: number;
    unverified_claims: number;
    quotable_claims: number;
    claims_without_support: number;
  };
  rows: LedgerRow[];
}

export interface EvidenceGapsView extends Envelope {
  core_claims_without_support: {
    code: string;
    claim_text: string;
    importance: string;
    verification_status: VerificationStatus;
    expected_source_kind: string;
    question_code: string;
  }[];
  supporting_links_without_locator: { claim: string; source: string; title: string; url: string }[];
  claims_with_contradicting_evidence: string[];
  unconfirmed_authorities: { code: string; citation: string; why: string[]; may_be_cited_as_binding: false }[];
}

// -------------------------------------------------------------------- analysis

export interface AgentOutput extends Record<string, unknown> {
  agent: string;
  title: string;
  duties: string[];
  kind: TaskKind;
  status: string;
  data: Record<string, unknown>;
  provenance: ProvenanceKind;
  machine_generated: true;
  requires_human_review: true;
  limitations: string[];
  model: Record<string, unknown> & { backend?: string; fallback_used?: boolean };
  invented_references: unknown[];
  headline: string;
}

export interface AgentRosterRow extends Record<string, unknown> {
  name: string;
  title: string;
  kind: TaskKind;
  stage: string;
  duties: string[];
  prompt: string;
  last_run: Record<string, unknown>;
  /** Where the last recorded output came from. The UI must not print "AI" without this. */
  origin: ModelOrigin;
  deterministic_fallback: boolean;
}

/** The four answers `origin` takes, plus the `NOT_CALLED` that a model row carries instead. */
export type ModelOrigin = "AI_INFERENCE" | "MODEL_CACHE_HIT" | "DETERMINISTIC" | "DETERMINISTIC_FALLBACK" | (string & {});

export interface AgentsView extends Envelope {
  count: number;
  agents: AgentRosterRow[];
  order: string[];
  /** `LLMGateway.describe()` at read time: which backend a run would use and why it might not. */
  model: Record<string, unknown> & { backend?: LlmBackend; available?: boolean; reason?: string };
  model_log: string;
  backend_state: Record<string, unknown>;
  /** Only on `POST /agents/run-all`: the fresh output of each agent, keyed by name. */
  results?: Record<string, AgentOutput>;
  /** `_status_tally` of each agent's `model.origin`: outcome word → agent names. */
  origins?: Record<string, string[]>;
  /** Same grouping over the agents' own `status` values. */
  statuses?: Record<string, string[]>;
  errored?: string[];
}

export interface ModelCallRow {
  id?: number;
  agent: string;
  /** `research_tasks.code` of the manifest task that made this call; empty for a call no task owns. */
  task?: string;
  purpose: string;
  backend: string;
  model: string;
  status: string;
  origin: string;
  fallback_used: boolean;
  fallback_reason: string;
  cache_hit: boolean;
  external_upload: boolean;
  attempts: number;
  latency_ms: number;
  prompt_chars: number;
  output_chars: number;
  input_tokens: number;
  output_tokens: number;
  cost_inr: number;
  error: string;
  occurred_at: string | null;
}

export interface ModelLogView extends Envelope {
  project: string;
  count: number;
  calls: ModelCallRow[];
  summary: Record<string, unknown>;
  legend: Record<string, string>;
}

export interface ReviewRow extends Record<string, unknown> {
  id: number;
  code: string;
  round_no: number;
  reviewer_role: string;
  manuscript_version_id: number | null;
  recommendation: string;
  summary: string;
  model_used: string;
  novelty: string;
  legal_significance: string;
  methodology: string;
  literature_coverage: string;
  analytical_weaknesses: string[];
  counterarguments: unknown[];
  unsupported_propositions: string[];
  major_revisions: string[];
  minor_revisions: string[];
  backend: string;
  created_at: string;
  is_sample_data: boolean;
}

export interface ReviewsView extends Envelope {
  count: number;
  reviews: ReviewRow[];
  recommendations_seen: string[];
}

export interface SynthesisTheme {
  code: string;
  name: string;
  papers: number;
  year_span: [number | null, number | null] | null;
  /** methodology → how many records in this theme carry it. */
  methodologies: Record<string, number>;
  seminal: { code: string; title: string; year: number | null; citations: number }[];
  recent: { code: string; title: string; year: number | null }[];
  codes: string[];
  /** One sentence from the backend about the theme, not a list. */
  notes: string;
}

export interface SynthesisBody extends Record<string, unknown> {
  total_records: number;
  included: number;
  year_span: [number | null, number | null];
  themes: SynthesisTheme[];
  unclassified: unknown[];
  methodology_coverage: Record<string, number>;
  jurisdiction_coverage: Record<string, number>;
  coverage_gaps: { kind: string; theme: string; papers: number; detail: string }[];
  /** Claim codes in this project's ledger counted by verification state — not implied by the themes. */
  claim_verification?: Record<string, number>;
  provenance: string;
}

export interface SynthesisView extends Envelope {
  synthesis: SynthesisBody;
  machine_derived: string;
  refresh?: string;
}

// ----------------------------------------------------------------- originality

export interface DimensionScores {
  topic_similarity: number;
  question_similarity: number;
  doctrinal_overlap: number;
  methodological_overlap: number;
  thesis_overlap: number;
  contribution_overlap: number;
  composite_overlap: number;
}

export interface OriginalityReport extends Record<string, unknown> {
  id: number;
  code: string;
  version: number;
  finding: OriginalityFinding;
  findings_possible: OriginalityFinding[];
  novelty_class: NoveltyClass;
  novelty_classes: NoveltyClass[];
  novelty_basis: NoveltyBasis;
  dimensions: DimensionScores | Record<string, never>;
  existing_landscape: string;
  closest_studies: {
    code: string;
    title: string;
    year: number | null;
    venue: string;
    doi: string | null;
    url: string;
    screening: string;
    methodology: string;
    peer_reviewed: boolean | null;
    scores: DimensionScores;
    shared_refs: string[];
    why: string;
  }[];
  similar_arguments: unknown[];
  underexamined_authorities: unknown[];
  disputed_questions: unknown[];
  potential_contribution: unknown[];
  alternative_formulations: unknown[];
  search_limitations: string[];
  method_notes: string;
  disclaimer: string;
  approval_state: ApprovalState;
  approved_by: string | null;
  approved_at: string;
  model_used: string;
  is_sample_data: boolean;
  generated_at: string;
  certificate: string | null;
}

export interface OriginalityView extends Envelope {
  count: number;
  certificate: string;
  latest: OriginalityReport | null;
  reports: OriginalityReport[];
}

export interface OverlapView extends Envelope {
  count: number;
  overlaps: {
    code: string;
    title: string;
    year: number | null;
    dimension: string;
    degree: number;
    composite_overlap: number;
    all_dimensions: DimensionScores;
    already_overlap: boolean;
    thesis_overlap_flag: boolean;
    note: string;
  }[];
}

// ------------------------------------------------------------------ manuscript

export interface ManuscriptRow extends Record<string, unknown> {
  id: number;
  project_id: number;
  version: number;
  label: string;
  kind: string;
  title: string;
  abstract: string | null;
  keywords: string[];
  word_count: number;
  citation_style: string;
  status: string;
  approval_state: ApprovalState;
  approved_by: string | null;
  approved_at: string;
  generated_by: string;
  model_used: string;
  style_profile_used: string;
  is_sample_data: boolean;
  outline: unknown[];
  bibliography_entries: number;
  stored_integrity_report: Record<string, unknown> | null;
  section_count: number;
  markers_in_body: number;
  notes: string;
  created_at: string;
  updated_at: string;
  body_markdown?: string;
  body_chars?: number;
  body_preview?: string;
}

export interface SectionRow extends Record<string, unknown> {
  id: number;
  ordinal: number;
  heading: string;
  purpose: string;
  words: number;
  chars: number;
  status: string;
  claim_codes: string[];
  source_ids: number[];
  markers: unknown[];
  needs_author_input: boolean;
  generated_by: string;
  model_used: string;
  is_sample_data: boolean;
  reviewer_notes: string;
}

export interface Posture extends Record<string, unknown> {
  sources: number;
  sources_verified: number;
  sources_by_verification: Record<string, number>;
  authorities_unconfirmed: number;
  thesis_state: string;
  generated_at: string;
  originality_certificate: string | null;
}

export interface ManuscriptView extends Envelope {
  manuscript: ManuscriptRow;
  sections: SectionRow[];
  coverage: {
    sections: { ordinal: number; heading: string; words: number; markers: number; needs_input: boolean }[];
    substantive_without_marker: number;
    total_markers: number;
  };
  posture: Posture;
  versions: {
    id: number;
    version: number;
    label: string;
    kind: string;
    words: number;
    status: string;
    approval_state: ApprovalState;
    is_sample_data: boolean;
    updated_at: string;
  }[];
  sample_data: boolean;
}

export interface IntegrityView extends Envelope {
  manuscript: { id: number; version: number; label: string; words: number; style: string; approval_state: ApprovalState; is_sample_data: boolean };
  derived_by: string;
  counts: Record<string, number>;
  unresolved_markers: {
    code?: string;
    kind?: string;
    form?: string;
    footnote_label?: string | null;
    location?: string;
    reason?: string;
  }[];
  marker_scan: {
    total: number;
    by_form: Record<string, number>;
    unresolved_codes: string[];
  };
  settled_language_over_unverified: Record<string, unknown>[];
  readiness: {
    level: string;
    blocking: { code: string; message: string; location?: string }[];
    warnings: { code: string; message: string; location?: string }[];
    information: { code: string; message: string; location?: string }[];
    note: string;
  };
  citation_checker: Record<string, unknown> | null;
  posture: Posture;
  limits: string[];
}

export interface NotesView extends Envelope {
  manuscript: { id: number; version: number; style: string };
  derived_by: string;
  note_count: number;
  notes: { n: number | null; text: string | null; codes: string[]; claim: string }[];
  notes_plain: string;
  notes_markdown: string;
  claims_sidebar: Record<string, unknown>[];
  warnings: string[];
  bibliography_stat: Record<string, unknown>;
  docx_note: string;
}

export interface ExportView extends Envelope {
  format: string;
  filename: string;
  media_type: string;
  chars: number;
  written_to_disk: false;
  text: string;
  banner: string;
  originality_certificate: string;
  posture: Posture;
  export_metadata: Record<string, unknown>;
}

// -------------------------------------------------------------------- journals

export interface JournalRow extends Record<string, unknown> {
  id: number;
  code: string;
  title: string;
  publisher: string;
  homepage: string;
  submission_url: string;
  author_guidelines_url: string;
  editorial_board_url: string;
  jurisdiction_focus: string[];
  subjects: string[];
  frequency: string;
  is_open_access: boolean | null;
  scope: string;
  apc: {
    amount_as_stated: string;
    verified_from_the_venues_own_page: boolean;
    notes: string;
    estimate: Record<string, unknown>;
    paid_by_this_platform: false;
  };
  peer_review_policy: string;
  peer_review_basis: string;
  indexing_claims_as_stated_by_the_venue: string[];
  legitimacy_state: string;
  state_version?: string;
  etag?: string;
  legitimacy_states_a_machine_may_reach: string[];
  legitimacy_states_only_a_human_may_record: string[];
  verification_status: VerificationStatus;
  red_flags: string[];
  flag_meanings: Record<string, string>;
  weaknesses: string[];
  ugc_care_note: string;
  match_score: number | null;
  match_rationale: string;
  shortlisted_rank: number | null;
  selected_for_submission: boolean;
  approval_state: ApprovalState;
  source_provider: string;
  is_sample_data: boolean;
  last_checked_at: string;
  issns?: Record<string, unknown>;
  indexing_checks?: Record<string, unknown>[];
}

export interface JournalsView extends Envelope {
  count: number;
  journals: JournalRow[];
  by_legitimacy_state: Record<string, number>;
  verdicts_only_a_human_may_record: string[];
  no_indexing_claim: string;
}

/** One weighted factor from the deterministic scorer; `note` says how the number was reached. */
export interface RecommendationFactor {
  score: number;
  note?: string;
  [key: string]: unknown;
}

/** One of the twelve due-diligence dimensions. NO_RECORD is an absence of evidence, not a pass. */
export interface RecommendationDimension {
  state: string;
  evidence: string | null;
  checked_at: string | null;
}

export interface RecommendationVenue {
  journal_id: number;
  code: string;
  title: string;
  publisher: string | null;
  issn: string | null;
  homepage: string | null;
  guidelines_url: string | null;
  score: number;
  weights: Record<string, number>;
  components: Record<string, RecommendationFactor>;
  flags: string[];
  fit_rationale: string | null;
  verification: Record<string, RecommendationDimension>;
  integrity: {
    state: string;
    warnings: string[];
    blocking: boolean;
    cannot_be_overridden: boolean;
    note: string;
  };
}

export interface PublicationPick extends RecommendationVenue {
  label: string;
}

export interface ActiveCFPRow extends Record<string, unknown> {
  code: string;
  title: string;
  organiser?: string | null;
  venue?: string | null;
  opportunity_type?: string | null;
  deadline?: string | null;
  days_remaining?: number | null;
  deadline_text?: string | null;
  status?: string | null;
  url?: string | null;
  source_name?: string | null;
}

export interface PublicationRecommendation extends Envelope {
  status: string;
  project: string;
  manuscript: { id: number; version: number; title: string; words: number; status: string } | null;
  score_basis: string;
  weights: Record<string, number>;
  considered: number;
  eligible: number;
  picks: PublicationPick[];
  alternatives: RecommendationVenue[];
  blocked: RecommendationVenue[];
  active_cfps: ActiveCFPRow[];
  cfp_count: number;
  remaining_budget_inr: number | null;
  integrity_warnings_cannot_be_overridden: boolean;
  cfp_availability_is_not_legitimacy: boolean;
  never_claimed: string[];
  human_gate: { gate: string; statement: string };
  no_submission: boolean;
}

export interface ShortlistView extends Envelope {
  count: number;
  shortlist: (JournalRow & { apc_estimate?: Record<string, unknown>; provisional_position?: number })[];
  ranked_by: string;
  manuscript: ManuscriptRow | null;
  remaining_budget_inr: number;
  auto_submission: true;
  columns_written: string[];
  rejected_venues_dropped: number;
}

export interface SubmissionRow extends Record<string, unknown> {
  id: number;
  code: string;
  project_id: number;
  journal_id: number;
  journal_code: string;
  journal_title: string;
  manuscript_id: number | null;
  manuscript_version: number | null;
  package_path: string;
  status: string;
  submitted: boolean;
  submitted_manually_on: string;
  submitted_by: string;
  submission_reference: string;
  submission_approval_state: ApprovalState;
  approved_at: string;
  gates: Record<string, string>;
  fees_expected_inr: number;
  word_limit: number | null;
  compliance_gaps: string[];
  checklist_items: number;
  formatting_notes: string;
  transmitted_by_this_platform: false;
  state_consistency: { consistent: boolean; detail: string };
  notes: string;
  created_at: string;
}

export interface SubmissionsView extends Envelope {
  count: number;
  submissions: SubmissionRow[];
  submitted_count: number;
  prepared_count: number;
  inconsistent_rows: string[];
  machine_writable_states: string[];
  transmitted_by_this_platform: false;
}

/** One indexing look-up on a venue row. `NOT_CHECKED` is an absence of look-up, not a finding. */
export interface JournalCheckRow extends Record<string, unknown> {
  index: string;
  status: string;
  verified: boolean;
  machine_checked: boolean;
  basis?: string;
  checked_on?: string;
  evidence_url?: string;
  note?: string;
  manual_instructions?: string;
}

export interface VenueLegitimacyView extends Envelope {
  journal: JournalRow;
  checks: JournalCheckRow[];
  checks_run_by_machine: string[];
  not_checked: string[];
  candidate_indexes: string[];
  verdict: null;
  who_can_decide: string;
  record_verdict_via: string;
  ugc_care: {
    is_a_look_up_list_not_an_approval_system: boolean;
    wording: string;
    list_url: string;
    stored_note: string;
  };
  no_indexing_claim: string;
  human_lookups_required: {
    index: string;
    official_list: string;
    url: string;
    secondary_url: string;
    list_document: string;
    reachable_as_recorded: string;
    how_to_check: string;
  }[];
  issn_authority: Record<string, unknown>;
  red_flags: string[];
  weaknesses: string[];
  apc: Record<string, unknown>;
  derived_by: string;
}

/** `searched: false` with a `reason` is the honest offline answer, not an empty field of venues. */
export interface VenueDiscoveryView extends Envelope {
  searched: boolean;
  count?: number;
  reason?: string;
  providers_enabled?: string[];
  free_sources_not_contacted?: { name: string; endpoint?: string; what?: string; cost?: string }[];
  providers?: { name: string; endpoint?: string; what?: string; cost?: string }[];
  topics_considered?: string[];
  topics_used?: string[];
  topics_derived_from_project?: boolean;
  jurisdiction_focus?: string;
  free_sources_only?: boolean;
  chargeable_sources_used?: string[];
  /** Rows when the search ran; a `{stored, created}` tally when it was refused before the network. */
  journals?: JournalRow[] | { stored: number; created: number };
  stored_total?: number;
  provider_reports?: Record<string, unknown>[];
  legitimacy_state_of_rows?: string;
  no_indexing_claim?: string;
  sample_data?: boolean;
}

// --------------------------------------------------------------------- costs

export interface BudgetSummary extends Record<string, unknown> {
  project_id: number;
  currency: string;
  budget_max_inr: number;
  spent_inr: number;
  committed_inr: number;
  estimated_inr: number;
  remaining_inr: number;
  paid_api_budget_inr: number;
  paid_api_spent_inr: number;
  paid_api_remaining_inr: number;
  paid_apis_enabled: boolean;
  entry_count: number;
  api_call_count: number;
  warning: boolean;
}

export interface CostsView extends Envelope {
  project_id: number;
  budget: BudgetSummary;
  tally_by_direction: Record<string, { entries: number; amount_inr: number }>;
  paid_api_controls: Record<string, unknown>;
  network_allowed: boolean;
  money_may_leave_this_platform: false;
}

export interface CostHistoryView extends Envelope {
  count: number;
  currency: string;
  entries_signed_by_a_person: number;
  entries: {
    entry_code: string;
    occurred_at: string | null;
    direction: string;
    provider: string;
    item: string;
    purpose: string;
    cost_class: CostClass;
    amount_inr: number;
    approved_by: string | null;
    receipt_or_reference: string | null;
    notes: string | null;
  }[];
}

export interface ApiUsageView extends Envelope {
  count: number;
  blocked_count: number;
  charged_count: number;
  charged_total_inr: number;
  block_reasons: string[];
  calls: {
    provider: string;
    endpoint: string;
    status: string;
    status_code: number | null;
    cache_hit: boolean;
    records_returned: number | null;
    cost_inr: number;
    cost_class: CostClass;
    blocked: boolean;
    block_reason: string | null;
    occurred_at: string | null;
  }[];
}

export interface CostsSummary extends Envelope {
  currency: string;
  global_allow_paid_apis: boolean;
  global_offline_mode: boolean;
  per_call_ceiling_inr: number;
  default_project_budget_inr: number;
  spend_warning_threshold: number;
  blocked_api_calls_recorded: number;
  totals: Record<string, number>;
  projects: Record<string, unknown>[];
  money_may_leave_this_platform: false;
}

// ------------------------------------------------------------ autonomous runs

export type FlowRunStatus =
  | "QUEUED"
  | "RUNNING"
  | "WAITING_HUMAN"
  | "PAUSED"
  | "FAILED"
  | "CANCELLED"
  | "COMPLETED"
  | (string & {});

/** One durable run row: the backend thread's own state, not the page's guess. */
export interface FlowRunView {
  id: number;
  code: string;
  status: FlowRunStatus;
  actor: string;
  actor_kind: string;
  active: boolean;
  current_phase: string;
  next_action: string;
  steps_done: number;
  chunks: number;
  max_steps: number;
  cancel_requested: boolean;
  stop_reason: string;
  last_error: string;
  started_at: string;
  heartbeat_at: string;
  finished_at: string;
  can_cancel: boolean;
  can_resume: boolean;
  detail: Record<string, unknown>;
}

export interface FlowCandidate extends Record<string, unknown> {
  id?: number;
  code: string;
  working_title?: string;
  problem_statement?: string;
  composite?: number | null;
  title?: string;
  publisher?: string;
  issn?: string;
  legitimacy_state?: string;
  verification_status?: string;
  match_score?: number;
  apc_amount?: string;
  source_provider?: string;
  basis?: string[];
  limitations?: string[];
  match_rationale?: string;
  selected_for_submission?: boolean;
}

export interface FlowNextAction extends Record<string, unknown> {
  type: string;
  requires?: "machine" | "human";
  phase?: string;
  label?: string;
  note?: string;
  reason?: string;
  candidates?: FlowCandidate[];
  approval_id?: number | null;
  gate?: string;
  title?: string;
  detail?: string;
  protocol?: { code: string; version: number; state: string; filled: number; missing_fields: string[] };
  ledger?: Record<string, number>;
  human_steps?: string[];
  steps?: { code: string; status: string; error: string }[];
  guarantee?: string;
}

export interface FlowRunRow {
  project: {
    code: string;
    title: string;
    jurisdiction: string;
    is_sample_data: boolean;
    budget_max_inr: number;
    budget_spent_inr: number;
    paid_api_approved: boolean;
  };
  run: FlowRunView;
  pending_approvals: number;
  current_phase: string;
  progress: { phases_done: number; phases_total: number; steps_done: number; steps_total: number } | null;
  next_action: FlowNextAction | null;
}

export interface FlowRunsView extends Envelope {
  count: number;
  active_count: number;
  waiting_human_count: number;
  runs: FlowRunRow[];
}

export interface ResearchAreaProfile {
  key?: string;
  name: string;
  weight: number;
  sub_interests: string[];
}

export interface ResearchObjectiveStated {
  priority: number;
  note: string;
}

/** §5.1's five objective kinds. Absent means never stated, which is not the same as stated zero. */
export interface ResearcherObjectives {
  scholarship?: ResearchObjectiveStated;
  professional_development?: ResearchObjectiveStated;
  policy_impact?: ResearchObjectiveStated;
  recognition?: ResearchObjectiveStated;
  income?: ResearchObjectiveStated;
}

export interface ProfileCompleteness {
  filled: string[];
  missing: string[];
  note: string;
}

export interface ResearcherProfileView extends Envelope {
  exists: boolean;
  completeness?: ProfileCompleteness;
  profile: {
    username: string;
    display_name: string;
    affiliation: string;
    orcid: string;
    interests: string[];
    disciplines: string[];
    legal_subjects: string[];
    jurisdictions: string[];
    /** §5.1 split. A primary jurisdiction and a comparator jurisdiction are different claims. */
    primary_jurisdictions?: string[];
    comparator_jurisdictions?: string[];
    languages?: string[];
    skills?: string[];
    hardware_constraints?: string[];
    database_access?: string[];
    model_constraints?: string[];
    objectives?: ResearcherObjectives;
    technology_interests: string[];
    financial_interests: string[];
    methodologies: string[];
    research_areas: ResearchAreaProfile[];
    avoid_areas: string[];
    publication_preferences: {
      open_access?: boolean;
      max_apc_inr?: number;
      preferred_publishers?: string[];
      required_indexes?: string[];
      preferred_styles?: string[];
    };
    weekly_hours: number;
    budget_inr: number;
    version?: number;
    updated_by: string;
    updated_at: string;
  };
}

export interface ProfileDefaultsView extends Envelope {
  profile: Omit<ResearcherProfileView["profile"], "username">;
}

export interface ProfileHistoryEntry {
  version: number;
  at: string;
  by: string;
  changed_fields: string[];
  note: string;
  after: Record<string, unknown>;
}

export interface ProfileHistoryView extends Envelope {
  version: number;
  count: number;
  history: ProfileHistoryEntry[];
}

// ------------------------------------------------------------------ research intelligence

export interface FeedbackEventRow extends Record<string, unknown> {
  id: number;
  project_id?: number | null;
  target_type: string;
  target_id: string;
  target_label: string;
  signal: string;
  reason_code: string;
  note: string;
  area_key: string;
  actor: string;
  actor_kind: string;
  profile_version?: number | null;
  rubric_version?: string;
  snapshot?: Record<string, unknown>;
  occurred_at: string;
}

export interface FeedbackView extends Envelope {
  project: string;
  count: number;
  signals_allowed: string[];
  target_types_allowed: string[];
  feedback: FeedbackEventRow[];
}

export interface PreferenceSuggestion extends Record<string, unknown> {
  id: number;
  fingerprint: string;
  project_id?: number | null;
  kind: string;
  area_key: string;
  area_name?: string;
  current_value?: unknown;
  proposed_value?: unknown;
  rationale?: string;
  sample_size?: number;
  source_event_ids?: number[];
  status: string;
  decided_by?: string;
  decided_at?: string;
  decision_note?: string;
  applied_profile_version?: number | null;
  applied_snapshot?: Record<string, unknown> | null;
  created_at?: string;
}

export interface SuggestionsView extends Envelope {
  count: number;
  summary: Record<string, unknown>;
  suggestions: PreferenceSuggestion[];
}

export interface ReadinessCheck extends Record<string, unknown> {
  id: string;
  label?: string;
  status: string;
  severity?: string;
  required?: boolean;
  weight?: number;
  evidence?: string;
}

export interface ReadinessBlocker {
  id: string;
  label?: string;
  status?: string;
  severity?: string;
  evidence?: string;
}

export interface ReadinessFinding {
  code: string;
  title?: string;
  verification_status: string;
}

export interface ReadinessAssessment extends Record<string, unknown> {
  id?: number;
  state: string;
  checks: ReadinessCheck[];
  blockers: ReadinessBlocker[];
  advisory_score?: number;
  advisory_note?: string;
  manuscript_id?: number | null;
  disclosure?: unknown;
  unresolved_claims?: ReadinessFinding[];
  unverified_sources?: ReadinessFinding[];
  limitations?: string[];
  never_claimed?: string[];
  is_acceptance_prediction?: boolean;
  all_mandatory_pass?: boolean;
  final_manuscript_approved?: boolean;
  machine_max_state?: string;
  human_approved?: boolean;
  approved_by?: string;
  approved_at?: string;
  final_manuscript_approval_id?: number | null;
  rubric_version?: string;
  created_at?: string;
}

export interface ReadinessView extends Envelope {
  project: string;
  states: string[];
  rubric_version: string;
  current: ReadinessAssessment | null;
  evaluation?: ReadinessAssessment;
  is_acceptance_prediction: boolean;
  never_claimed: string[];
  limitations?: string[];
  severities?: string[];
}

export interface ReadinessHistoryView extends Envelope {
  project: string;
  count: number;
  assessments: ReadinessAssessment[];
}

export interface EvidenceReviewLatest {
  id: number;
  actor: string;
  note: string;
  ledger_hash: string;
  snapshot?: Record<string, unknown>;
  reviewed_at?: string;
}

export interface EvidenceReviewStatus {
  recorded: boolean;
  latest?: EvidenceReviewLatest | null;
  current_ledger_hash?: string;
  stale?: boolean | null;
  stale_note?: string;
  note?: string;
}

export interface EvidenceReviewView extends Envelope {
  project: string;
  review: EvidenceReviewStatus;
}

export interface ApprovalPacket extends Record<string, unknown> {
  packet_version: string;
  generated_at: string;
  project: { code: string; title: string; status?: string; [key: string]: unknown };
  gate: {
    gate?: string | null;
    is_human_gate?: boolean;
    decidable_by?: string;
    effect_of_approving?: string;
    does_not_do?: string;
    approval?: Record<string, unknown> | null;
    [key: string]: unknown;
  };
  summary?: unknown;
  artifact_versions: Record<string, unknown>;
  evidence: Record<string, unknown>;
  evidence_review?: unknown;
  unknowns?: unknown;
  history?: unknown;
  provisional?: boolean;
  is_approval?: boolean;
  performs_action?: boolean;
  note?: string;
}

export interface ApprovalPacketView extends Envelope {
  project: string;
  packet: ApprovalPacket;
}

export interface AnalyticsOverview extends Envelope {
  scope: { project_id?: number | null; local_only: boolean; telemetry_sent: boolean };
  generated_at?: string;
  sections: Record<string, unknown>;
  data_sources?: unknown;
  label_legend?: Record<string, string>;
}

export interface EvaluationResultRow {
  id: string;
  description?: string;
  passed: boolean;
  error?: string;
  duration_ms?: number;
}

export interface EvaluationRunRow extends Record<string, unknown> {
  id?: number;
  code?: string;
  suite?: string;
  suite_version?: string;
  status?: string;
  total?: number;
  passed?: number;
  failed?: number;
  score?: number;
  policy_version?: string;
  metrics?: Record<string, unknown>;
  environment?: Record<string, unknown>;
  created_by?: string;
  created_at?: string;
  finished_at?: string;
  results?: EvaluationResultRow[];
}

export interface EvaluationRunsView extends Envelope {
  count: number;
  suite: string;
  suite_version?: string;
  runs: EvaluationRunRow[];
}

export interface GovernancePolicyView extends Envelope {
  policy_version: string;
  snapshot: Record<string, unknown>;
  change_kinds: string[];
  evaluation_required_kinds: string[];
}

export interface ChangeProposalRow extends Record<string, unknown> {
  id?: number;
  code?: string;
  kind: string;
  title: string;
  rationale?: string;
  current_version?: string;
  proposed_version?: string;
  diff?: Record<string, unknown>;
  status: string;
  proposed_by?: string;
  created_at?: string;
  approved_by?: string;
  decided_by?: string;
  decided_at?: string;
  decision_note?: string;
  evaluation_run_id?: number | null;
  evaluation_comparison?: Record<string, unknown> | null;
  applied_at_runtime?: boolean;
}

export interface ChangeProposalsView extends Envelope {
  count: number;
  proposals: ChangeProposalRow[];
}

// ------------------------------------------------------- environment configuration

export type EnvironmentInputType =
  | "text"
  | "number"
  | "boolean"
  | "select"
  | "password"
  | "url"
  | "path"
  | "list"
  | "json"
  | (string & {});

export interface EnvironmentValidation {
  type: string;
  min?: number | null;
  max?: number | null;
  choices?: string[] | null;
  pattern?: string | null;
  rules: string[];
}

export interface EnvironmentSettingView {
  env_name: string;
  field: string;
  group: string;
  label: string;
  description: string;
  input_type: EnvironmentInputType;
  secret: boolean;
  required: boolean;
  default: string | number | boolean | null;
  validation: EnvironmentValidation;
  restart_required: boolean;
  configured: boolean;
  secret_status?: "configured" | "missing";
  source: "environment" | "dotenv" | "default" | "runtime" | "not_configured" | (string & {});
  in_environment: boolean;
  in_dotenv: boolean;
  pending_restart: boolean;
  status: "applied" | "saved_restart_required" | "validation_failed" | "not_configured" | (string & {});
  status_label: string;
  validation_errors: string[];
  value?: string | number | boolean;
}

export interface EnvironmentGroupView {
  id: string;
  label: string;
  description: string;
  settings: EnvironmentSettingView[];
}

export interface EnvironmentRestartState {
  required: boolean;
  pending: string[];
  message: string;
}

export interface EnvironmentConfigView extends Envelope {
  config_file: string;
  config_exists: boolean;
  config_file_error: string;
  groups: EnvironmentGroupView[];
  restart: EnvironmentRestartState;
  invalid: string[];
  policy: string;
  secrets_policy: string;
}

export interface EnvironmentSchemaView extends Envelope {
  config_file: string;
  config_exists: boolean;
  groups: EnvironmentGroupView[];
  count: number;
}

export interface EnvironmentValidateView extends Envelope {
  valid: boolean;
  env_name: string;
  secret?: boolean;
  normalized?: string | null;
  errors: string[];
  message: string;
}

export interface EnvironmentMutationView extends Envelope {
  action: "update" | "clear" | (string & {});
  saved: boolean;
  cleared: boolean;
  env_name: string;
  setting: EnvironmentSettingView;
  restart_required: boolean;
  status_label: string;
  message: string;
}

export interface EnvironmentRestartStatusView extends Envelope {
  restart_required: boolean;
  pending: string[];
  invalid: string[];
  message: string;
  note: string;
}

// ------------------------------------------------------- tasks.py (manifest orchestration)

/**
 * The manifest's own twelve states (`domain/task_states.MANIFEST_STATES`), which are finer than
 * `TaskStatus`: a step a worker is holding is `claimed`, and a step stopped by policy is `blocked`
 * with the reason on its event. `string & {}` stays on the union because a document from a newer
 * backend may declare a state this build has never seen — the board must render it, not drop the row.
 */
export type ManifestState =
  | "pending"
  | "ready"
  | "claimed"
  | "running"
  | "validating"
  | "blocked"
  | "retry_wait"
  | "needs_human_review"
  | "completed"
  | "failed"
  | "cancelled"
  | "skipped"
  | (string & {});

/** One thing the document asks for that this build cannot honour. Never omitted, never a pass. */
export interface TaskGapRow extends Record<string, unknown> {
  kind: string;
  code: string;
  task_id?: string;
  detail?: string;
}

/** A requested tool resolved against the adapters and vendor registry that actually exist. */
export interface TaskToolRow extends Record<string, unknown> {
  tool: string;
  kind: string;
  status: "available" | "gated" | "unavailable" | (string & {});
  backing: string;
  provider_ids: string[];
  gate: string;
  note: string;
}

/** A declared agent role mapped onto the registered roster, with the code that proves the mapping. */
export interface TaskRoleRow extends Record<string, unknown> {
  role: string;
  agent: string;
  kind: string;
  available: boolean;
  evidence: string;
  note: string;
}

/**
 * Ceilings as the document wrote them. `declared` names the four counters it actually set: each defaults
 * to 0, so without it "0 external requests" (a rule) and "left alone" (no rule) look alike. Money needs
 * no such marker, which is why `cost_limit` is absent from `declared` — a null there already means unset.
 */
export interface TaskBudgetCeilings extends Record<string, unknown> {
  max_model_calls: number;
  max_input_tokens: number;
  max_output_tokens: number;
  max_external_requests: number;
  cost_limit: number | null;
  currency: string;
  declared: string[];
}

export interface TaskDeclaration extends Record<string, unknown> {
  task_id: string;
  name: string;
  task_type: string;
  priority: string;
  base_step_code: string;
  step: Record<string, unknown>;
  dependencies: { task_id: string; required_output: string; condition: string }[];
  worker_pool: string;
  max_parallel_instances: number;
  idempotency_key: string;
  inputs: Record<string, unknown>[];
  output_contract: {
    artifact_type: string;
    format: string;
    required_fields: string[];
    declared_not_emitted: Record<string, string>;
  };
  quality_checks: Record<string, unknown>[];
  acceptance_criteria: string[];
  tools: TaskToolRow[];
  roles: TaskRoleRow[];
  gate: Record<string, unknown>;
  prohibited_actions: string[];
  budget: TaskBudgetCeilings;
  failure_policy: Record<string, unknown>;
  gap_count: number;
}

export interface TaskManifestDocument extends Record<string, unknown> {
  accepted: boolean;
  schema_version: string;
  manifest_version: string;
  manifest_type: string;
  workflow: Record<string, unknown>;
  defaults: Record<string, unknown>;
  policies: Record<string, string>;
  runtime_state_contract: Record<string, unknown>;
  observability: Record<string, unknown>;
  task_count: number;
  counts: Record<string, number>;
  tasks: TaskDeclaration[];
  gaps: TaskGapRow[];
  rejection_codes: string[];
}

/** `status: "rejected"` carries this instead of a plan; the board renders it rather than hiding it. */
export interface TaskRejection extends Record<string, unknown> {
  code: string;
  message: string;
  kind: string;
  request_id?: string;
  detail?: string;
}

export interface TaskManifestView extends Envelope {
  status: "ok" | "rejected" | (string & {});
  project: string;
  count: number;
  manifest?: TaskManifestDocument;
  error?: TaskRejection;
  note?: string;
}

export interface TaskGraphView extends Envelope {
  status: "ok" | "rejected" | (string & {});
  project: string;
  count: number;
  graph?: {
    workflow_id: string;
    entry: string[];
    terminal: string[];
    order: string[];
    edges: { from: string; to: string }[];
    nodes: TaskDeclaration[];
    gaps: TaskGapRow[];
  };
  gates?: Record<string, unknown>[];
  platform_states?: ManifestState[];
  error?: TaskRejection;
  note?: string;
}

export interface TaskValidateView extends Envelope {
  status: "ok" | "rejected" | (string & {});
  valid: boolean;
  project: string;
  count: number;
  manifest?: TaskManifestDocument;
  gaps?: TaskGapRow[];
  actor?: string;
  actor_kind?: string;
  performs_gated_action?: boolean;
  error?: TaskRejection;
  note?: string;
}

/**
 * One declared task as the run currently stands it. Every field is a persisted row, not a guess.
 *
 * Named apart from the older `TaskRow` above, which describes a pipeline step of the 47-step runner and
 * shares only its English name with this: same field names there mean the engine's row, not the
 * manifest's. Two shapes under one identifier would merge into one interface requiring both, so neither
 * route's rows would satisfy it.
 */
export interface ManifestTaskRow extends Record<string, unknown> {
  task_id: string;
  name: string;
  task_type: string;
  worker_pool: string;
  max_parallel_instances: number;
  manifest_state: ManifestState;
  task_status: string;
  queue_state: string;
  queue_owner: string;
  attempt: number;
  attempts: number;
  max_attempts: number;
  error: string;
  cost_inr: number;
  estimated_cost_inr: number;
  gate: string;
  gate_required: boolean;
  ready: boolean;
  blockers: string[];
  dependencies: string[];
  required_outputs: { task_id: string; required_output: string; condition: string }[];
  artifact_type: string;
  gap_count: number;
  started_at: string;
  finished_at: string;
  /**
   * Only on `/tasks/blocked`. A gate or a spent budget gives one sentence; a plain block gives the
   * blocker list, so the same field arrives as either a string or an array of them.
   */
  needs?: string | string[];
}

export interface TaskBoardView extends Envelope {
  status: "ok" | "rejected" | (string & {});
  project: string;
  count: number;
  run?: FlowRunView | null;
  platform_states?: ManifestState[];
  states?: Partial<Record<ManifestState, number>>;
  tasks?: ManifestTaskRow[];
  ready_count?: number;
  waiting_human?: string[];
  gaps?: TaskGapRow[];
  error?: TaskRejection;
  note?: string;
}

/** A worker holding a lease. An expired one is what the reclaim sweep takes back, not a dead task. */
export interface TaskLeaseHolder extends Record<string, unknown> {
  task_id: string;
  owner: string;
  state: string;
  attempt: number;
  lease_until: string;
  lease_expired: boolean;
  heartbeat_at: string;
}

export interface TaskPoolRow extends Record<string, unknown> {
  pool: string;
  /** what the claim path refuses to exceed, computed by the same function the worker calls */
  capacity: number;
  declared: number;
  active: number;
  queued: number;
  waiting_approval: number;
  held_by: TaskLeaseHolder[];
  rows: number;
}

export interface TaskWorkersView extends Envelope {
  status: "ok" | "rejected" | (string & {});
  project: string;
  count: number;
  run?: FlowRunView | null;
  pools?: TaskPoolRow[];
  active?: number;
  rows?: number;
  threads?: number;
  per_task_instances?: Record<string, number>;
  worker_threads_live?: number;
  worker_threads?: Record<string, unknown>[];
  error?: TaskRejection;
  note?: string;
}

export interface TaskBlockedList extends Envelope {
  status: "ok" | "rejected" | (string & {});
  project: string;
  count: number;
  run?: FlowRunView | null;
  tasks?: ManifestTaskRow[];
  human_only?: string[];
  error?: TaskRejection;
  note?: string;
}

export interface TaskArtifactRow extends Record<string, unknown> {
  id: number;
  task_id: number | null;
  task_code: string;
  kind: string;
  artifact_type: string;
  storage: string;
  ref: string;
  path: string;
  sha256: string;
  bytes: number;
  generated_by: string;
  created_at: string;
  contract_ok: boolean;
  /** false means the output exists but does not hold what its contract declared, so dependents stay blocked */
  pass_to_dependents: boolean;
  missing_fields: string[];
  declared_not_emitted: string[];
  failed_checks: Record<string, unknown>[];
  checkpoint_version: number | null;
}

export interface TaskArtifactsView extends Envelope {
  status: string;
  project: string;
  count: number;
  artifacts?: TaskArtifactRow[];
  contract_ok_count?: number;
  error?: TaskRejection;
  note?: string;
}

/** One entry of the task event stream — the eleven audit fields, as columns, replayable by id. */
export interface TaskEventRow extends Record<string, unknown> {
  event_id: string;
  task_instance_id: string;
  project_id: number;
  agent_role: string;
  agent_version: string;
  timestamp: string;
  actor_type: string;
  action: string;
  input_artifact_ids: string[];
  output_artifact_ids: string[];
  policy_decision: string;
  cursor: number;
  queue_id: number;
  detail: Record<string, unknown>;
}

export interface TaskEventsView extends Envelope {
  status: string;
  project: string;
  count: number;
  events?: TaskEventRow[];
  after?: number;
  has_more?: boolean;
  error?: TaskRejection;
  note?: string;
}

export interface TaskBudgetView extends Record<string, unknown> {
  ceilings: TaskBudgetCeilings;
  used: {
    model_calls: number;
    input_tokens: number;
    output_tokens: number;
    external_requests: number;
  };
  cost_inr: number;
  halted_by: Record<string, unknown>;
  /** what an unset ceiling means, in the backend's words: unset is not unlimited */
  unset_means: string;
}

export interface TaskDetailView extends Envelope {
  status: "ok" | "rejected" | (string & {});
  project: string;
  count: number;
  run?: FlowRunView | null;
  task?: ManifestTaskRow;
  declared?: TaskDeclaration;
  budget?: TaskBudgetView;
  row?: Record<string, unknown>;
  artifacts?: TaskArtifactRow[];
  events?: TaskEventRow[];
  error?: TaskRejection;
  note?: string;
}

/** A command that was carried out: the run it planned, and what it promises not to have done. */
export interface TaskRunView extends Envelope {
  status: string;
  created?: boolean;
  run?: Record<string, unknown>;
  workflow?: string;
  planned?: number;
  ready?: { task_id: string; worker_pool: string; max_parallel_instances: number; queue_id: number; enqueued: boolean }[];
  gaps?: number;
  released?: string[];
  resumed?: boolean;
  waiting_human?: string[];
  ready_now?: string[];
  worker_threads_live?: number;
  performs_gated_action?: boolean;
  guarantee?: string;
  actor?: string;
  actor_kind?: string;
  project?: string;
  note?: string;
}

export interface TaskCommandView extends Envelope {
  status: string;
  task_id?: string;
  state?: ManifestState;
  changed?: boolean;
  leases_released?: number;
  left_to_finish?: number[];
  dependents_blocked?: string[];
  attempts?: number;
  queue_id?: number;
  enqueued?: boolean;
  reopened?: string[];
  performed_action?: boolean;
  error?: TaskRejection;
  note?: string;
}
