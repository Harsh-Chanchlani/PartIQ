// Mirrors Backend/app/schemas.py and the request models in Backend/app/main.py.

export type ProjectType = "irrigation" | "water_level_alarm" | "motion_light";
export type CheckStatus = "PASS" | "WARN" | "FAIL" | "UNKNOWN";
export type SpecValue = boolean | number | string | string[] | null;

export interface Requirements {
  project_type: ProjectType;
  controller: "esp32" | "arduino_uno" | null;
  wifi: boolean;
  power: "usb" | "battery" | "adapter" | null;
  budget_inr: number | null;
  notes: string[];
  missing_questions: string[];
}

export interface Spec {
  value: SpecValue;
  unit: string | null;
  condition: string | null;
  source_file: string | null;
  source_page: number | null;
  page_ref: string | null;
  verified: boolean;
  source_field: string;
}

export interface Pin {
  name: string;
  kind: string;
  voltage: number | null;
  description: string | null;
  voltage_note: string | null;
}

export interface Component {
  id: string;
  name: string;
  category: string;
  category_label: string | null;
  manufacturer: string | null;
  part_number: string | null;
  price_inr: number | null;
  price_source: string | null;
  datasheet_file: string | null;
  specs: Record<string, Spec>;
  pins: Pin[];
  wokwi_part: string | null;
  // NextGen catalogue columns (absent from older catalogues → defaults)
  subcategory?: string | null;
  family_id?: string | null;
  form_factor?: string | null;
  tier?: "A" | "B" | "C";
  capabilities?: string[];
  interface?: string | null;
}

export interface Citation {
  file: string;
  page: number;
  text_snippet: string;
  source?: "curated" | "upload"; // "upload": user-uploaded datasheet, not reviewed
}

/** Trust label set by the design agent: VERIFIED (template / recipe), AI_PROPOSED (catalogue part, pins validated,
 * rules run), AI_SUGGESTED (off-catalogue, partial data or unvalidated: a person must check it). */
export type Provenance = "VERIFIED" | "AI_PROPOSED" | "AI_SUGGESTED";

export interface SelectedPart {
  role: string;
  component_id: string;
  ref: string | null;
  quantity: number;
  reason: string;
  citations: Citation[];
  alternatives: string[];
  warnings: string[];
  provenance?: Provenance | null;
  function?: string | null; // the plan function this part serves (design agent)
}

export interface Connection {
  from_ref: string;
  from_pin: string;
  to_ref: string;
  to_pin: string;
  net: string;
  unresolved?: boolean; // catalogue data could not build this wire: a human must check it
  reason?: string | null;
  provenance?: Provenance | null;
}

/** A part the design needs that the catalogue does not have (never priced, no specs). */
export interface OffCatalogueItem {
  ref: string;
  function: string;
  generic_name: string;
  why_needed: string;
  typical_interface: string | null;
  buy_search_keywords: string[];
  cautions: string[];
  quantity: number;
  provenance: Provenance;
}

export interface PlanFunction {
  name: string;
  description: string;
  capability_hint: string | null;
}

/** What the design agent understood from the request (Step A). */
export interface DesignPlan {
  project_name: string;
  goal_summary: string;
  plain_language_restatement: string;
  functions: PlanFunction[];
  behaviour: string;
  power: string;
  environment: string;
  needs_wifi: boolean;
  controller_preference: "esp32" | "arduino_uno" | null;
  matches_template: ProjectType | null;
  mains_requested: boolean;
  safety_note: string | null;
  assumptions: string[];
  blocking_questions: string[];
}

export interface CheckResult {
  rule_id: string;
  status: CheckStatus;
  components: string[];
  message: string;
  fix: string | null;
}

export interface BomLine {
  component_id: string;
  name: string;
  quantity: number;
  unit_price_inr: number | null;
  line_total_inr: number | null;
  price_source: string | null;
}

export interface GenerateResponse {
  project_type: ProjectType | null;
  parts: SelectedPart[];
  bom: BomLine[];
  bom_total_inr: number | null;
  bom_partial: boolean;
  pin_map: Record<string, string>;
  wiring: Connection[];
  checks: CheckResult[];
  firmware: Record<string, string>;
  wokwi_diagram: Record<string, unknown>;
  simulation_notes: string[];
  explanation: string;
  questions: string[];
  notes: string[];
  timings_ms: Record<string, number>;
  mode?: DesignMode;
  design?: HardwareDesign | null;
  firmware_note?: string | null;
  unsupported?: string[];
  plan?: DesignPlan | null; // design agent only
  off_catalogue?: OffCatalogueItem[]; // design agent only
}

export type DesignMode = "template" | "dynamic" | "agent";

// ── design IR (Backend/app/design/models.py) ──────────────────────────────────
export type DesignStatus =
  | "DRAFT" | "NEEDS_CLARIFICATION" | "NEEDS_HUMAN_REVIEW" | "VALIDATED_WITH_WARNINGS"
  | "GENERATION_READY" | "COMPLETED" | "FAILED";

export interface FunctionalBlock {
  id: string;
  label: string;
  capability: string;
  role_id: string | null;
  notes: string[];
}

export interface ComponentRole {
  role_id: string;
  ref: string | null;
  capability: string | null;
  interface: string | null;
  category: string | null;
  selected_component_id: string | null;
  candidates: string[];
  suggestions: string[]; // Tier B ids (partial data), never auto-selected
  selection_status: "SELECTED" | "NO_TIER_A_MATCH" | "NEEDS_INPUT";
  evidence: Citation[];
}

export interface HardwareDesign {
  schema_version: number;
  project_name: string;
  description: string;
  mode: DesignMode;
  template_id: ProjectType | null;
  controller_role: string;
  blocks: FunctionalBlock[];
  roles: ComponentRole[];
  connections: Connection[];
  pin_map: Record<string, string>;
  unsupported_requirements: string[];
  assumptions: string[];
  open_questions: string[];
  status: DesignStatus;
}

// ── projects (Backend/app/project/api.py) ─────────────────────────────────────
export interface ProjectOut {
  id: string;
  name: string;
  description: string;
  mode: DesignMode | null;
  current_version_id: string | null;
  current_version_number: number | null;
  created_at: string;
  updated_at: string;
}

export interface ArtifactOut {
  id: string;
  artifact_type: string;
  status: "CURRENT" | "FAILED";
  reused: boolean;
  input_hash: string | null;
  content_hash: string | null;
  generator_version: string;
  error: string | null;
  created_at: string;
  download_url: string | null;
}

export interface VersionOut {
  id: string;
  version_number: number;
  parent_version_id: string | null;
  change_summary: string;
  status: "CURRENT" | "SUPERSEDED" | "FAILED";
  created_at: string;
  requirements: Record<string, unknown> | null;
  design: HardwareDesign | null;
  artifacts: ArtifactOut[];
  result: GenerateResponse | null;
}

export interface ProjectDetail {
  project: ProjectOut;
  version: VersionOut | null;
}

export interface ChangeRequest {
  kind: string;
  target: string | null;
  value: boolean | number | string | null;
  clarification_question: string | null;
}

export interface ChangeImpact {
  requested: ChangeRequest | null; // structured change (earlier flow); null for design-agent changes
  summary?: string; // the change in plain English (design agent)
  changed_requirements: string[];
  changed_components: { role: string; old: string | null; new: string | null }[];
  rebuilt_artifacts: string[];
  reused_artifacts: string[];
  new_warnings: CheckResult[];
  new_failures: CheckResult[];
}

/** A follow-up button suggested by the backend: "send" posts `message` to this project, "new_project" starts one. */
export interface NextAction {
  label: string;
  message: string;
  kind: "send" | "new_project";
}

/** One lookup the model made while deciding ("How I decided"); never contains hidden reasoning. */
export interface TraceEntry {
  step: string;
  tool: "get_part" | "search_parts" | "ask_datasheet" | string;
  args: Record<string, unknown>;
  summary: string;
  citations: { file: string; page: number }[];
  error: boolean;
  cached: boolean;
}

export interface Outcome {
  status: "UPDATED" | "NEEDS_CLARIFICATION" | "FAILED" | "ANSWERED"; // ANSWERED: reply only, no new version
  project: ProjectOut;
  version: VersionOut | null;
  question: string | null;
  impact: ChangeImpact | null;
  error: { error_code: string; message: string; artifact_type?: string } | null;
  reply?: string | null;
  next_actions?: NextAction[];
  intent?: string | null;
  trace?: TraceEntry[];
  served_by?: ServedBy | null;
}

export interface MessageOut {
  id: string;
  role: "user" | "assistant";
  content: string;
  structured_data: {
    status?: Outcome["status"];
    impact?: ChangeImpact;
    questions?: string[];
    error?: Outcome["error"];
    next_actions?: NextAction[];
    intent?: string;
    design_status?: DesignStatus | null;
    trace?: TraceEntry[];
    served_by?: ServedBy | null;
  } | null;
  created_at: string;
}

export interface ComponentSummary {
  id: string;
  name: string;
  category: string;
  category_label: string | null;
  part_number: string | null;
  tier: "A" | "B" | "C";
  partial_data: boolean;
  origin: "catalogue" | "upload";
  label: string | null; // e.g. "uploaded — unreviewed"
}

export type DatasheetStatus = "QUEUED" | "EXTRACTING" | "EMBEDDING" | "DONE" | "FAILED";

export interface Datasheet {
  id: string;
  datasheet_id: string;
  component_id: string;
  original_filename: string;
  display_name: string;
  doc_hash: string;
  size_bytes: number;
  page_count: number | null;
  chunk_count: number | null;
  status: DatasheetStatus;
  progress: number;
  error_code: string | null;
  error_message: string | null;
  created_at: string;
  completed_at: string | null;
  duplicate: boolean;
}

/** One entry of the datasheet registry (GET /api/datasheets): curated or uploaded. */
export interface RegistryDatasheet {
  id: string;
  file_name: string;
  title: string | null;
  manufacturer: string | null;
  part_number: string | null;
  component_ids: string[];
  components: { id: string; name: string; tier: string | null; category: string | null }[];
  page_count: number | null;
  chunk_count: number | null;
  doc_hash: string;
  source: "curated" | "uploaded";
  status: DatasheetStatus | "NOT_INDEXED";
  progress: number;
  error_code: string | null;
  error_message: string | null;
  review_status: "reviewed" | "unreviewed";
  created_at: string | null;
  file_url: string;
}

export interface RegistryPage {
  items: RegistryDatasheet[];
  total: number;
  page: number;
  page_size: number;
}

export type AskScope = "this" | "selected" | "all";

export interface AskCitation {
  id: string | null;
  datasheet_id: string | null;
  file_name: string;
  page: number;
  snippet: string;
  cited: boolean;
  source: "curated" | "upload";
}

export interface AskDatasheetsResult {
  answer: string;
  citations: AskCitation[];
  served_by: ServedBy | null;
  no_answer: boolean;
  llm_offline: boolean;
  status: string;
}

export interface NewPartIn {
  name: string;
  manufacturer: string;
  part_number: string;
  category: string;
}

export interface AskSource {
  id: string;
  file: string;
  page: number;
  section: string | null;
  text: string;
  source: "curated" | "upload";
  cited: boolean;
}

export interface AskResult {
  answer: string;
  status: "answered" | "partial" | "insufficient";
  sources: AskSource[];
}

export interface CatalogueStatus {
  components: number;
  with_capabilities: number;
  demo_overlay: boolean;
}

/** /api/generate/from-chat returns this when requirements are still incomplete. */
export interface NeedsAnswers {
  requirements: Requirements;
  questions: string[];
}

export type FromChatResponse = GenerateResponse | NeedsAnswers;

export function isResult(r: FromChatResponse): r is GenerateResponse {
  return "parts" in r;
}

export interface ChatTurn {
  role: "user" | "assistant";
  content: string;
}

export interface AIHealth {
  mode: "mock" | "live";
  ok: boolean;
  model: string | null;
  error: string | null;
  /** Which provider the next request goes to (live mode). */
  active?: "primary" | "fallback" | "none";
  primary?: { ok: boolean; model: string | null; latency_ms: number | null; last_error: string | null } | null;
  fallback?: {
    provider: BackupProvider; enabled: boolean; ok: boolean; model: string | null;
    requests_today: number; limit: number; error: string | null;
  } | null;
  /** HPC vision server (present when the server supports page-image reading). */
  vision?: { configured: boolean; ok: boolean; model: string | null; latency_ms: number | null; error: string | null };
}

/** The backup LLM providers (LLM_FALLBACK_PROVIDER). */
export type BackupProvider = "nvidia" | "grok" | "groq";

export const BACKUP_LABELS: Record<string, string> = { nvidia: "NVIDIA", grok: "Grok", groq: "Groq" };

/** Which LLM produced a reply: the HPC primary, the backup (NVIDIA / Grok / Groq), or mock fixtures. */
export interface ServedBy {
  provider: "primary" | BackupProvider | "mock" | string;
  model: string;
  calls?: Record<string, number>;
}

export interface CoveredRole {
  role: string;
  component_id: string;
}

export interface MissingRole {
  role: string;
  category: string;
  cheapest_option: string;
  cheapest_option_name: string;
  price_inr: number | null;
}

export interface ProjectSuggestion {
  project_type: ProjectType;
  name: string;
  can_build: boolean;
  controller: string;
  covered_roles: CoveredRole[];
  missing_roles: MissingRole[];
  extra_cost_inr: number | null;
  extra_cost_partial: boolean;
  requirements: Requirements;
}
