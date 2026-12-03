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
}

export interface Citation {
  file: string;
  page: number;
  text_snippet: string;
}

export interface SelectedPart {
  role: string;
  component_id: string;
  ref: string | null;
  quantity: number;
  reason: string;
  citations: Citation[];
  alternatives: string[];
  warnings: string[];
}

export interface Connection {
  from_ref: string;
  from_pin: string;
  to_ref: string;
  to_pin: string;
  net: string;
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
