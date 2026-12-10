// Typed fetch helpers for the ProtoPilot API. Errors are {error_code, message}.
import type {
  AIHealth, ArchitectureViews, AskDatasheetsResult, AskResult, BomLine, CatalogueStatus, ChatTurn, Component, ComponentSummary, Datasheet, FromChatResponse,
  GenerateResponse, MessageOut, NewPartIn, Outcome, ProjectDetail, ProjectOut, ProjectSuggestion, ProjectType,
  RegistryDatasheet, RegistryPage, Requirements, VersionOut,
} from "./types";

export const API_URL = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, "") ?? "http://localhost:8002";

export class ApiError extends Error {
  constructor(public code: string, message: string, public status: number,
              public extra: Record<string, unknown> = {}) {
    super(message);
  }
}

async function request(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...init,
      // JSON bodies only: a FormData upload must let the browser set its multipart boundary
      headers: { ...(typeof init?.body === "string" ? { "Content-Type": "application/json" } : {}), ...(init?.headers ?? {}) },
    });
  } catch (e) {
    if ((e as Error)?.name === "AbortError") throw new ApiError("cancelled", "Stopped.", 0);
    throw new ApiError("network_error", "Cannot reach the ProtoPilot API. Is the backend running?", 0);
  }
  if (!response.ok) {
    let code = "http_error";
    let message = `Request failed (HTTP ${response.status}).`;
    let extra: Record<string, unknown> = {};
    try {
      const body = await response.json();
      if (body?.error_code) code = body.error_code;
      if (body?.message) message = body.message;
      extra = body ?? {};
    } catch { /* not JSON */ }
    throw new ApiError(code, message, response.status, extra);
  }
  return response;
}

async function json<T>(path: string, init?: RequestInit): Promise<T> {
  return (await request(path, init)).json() as Promise<T>;
}

const post = (body: unknown): RequestInit => ({ method: "POST", body: JSON.stringify(body) });

export const getAIHealth = () => json<AIHealth>("/api/ai/health");

export const getComponents = () => json<Component[]>("/api/components");

export const generateFromChat = (message: string, history: ChatTurn[]) =>
  json<FromChatResponse>("/api/generate/from-chat", post({ message, history }));

export const generate = (requirements: Requirements) =>
  json<GenerateResponse>("/api/generate", post({ requirements }));

export const suggestFromInventory = (componentIds: string[]) =>
  json<ProjectSuggestion[]>("/api/suggest-from-inventory", post({ component_ids: componentIds }));

export async function exportBomCsv(bom: BomLine[], total: number | null, partial: boolean): Promise<Blob> {
  return (await request("/api/export/bom.csv", post({ bom, bom_total_inr: total, bom_partial: partial }))).blob();
}

export async function exportFirmwareZip(projectType: ProjectType, firmware: Record<string, string>,
                                        diagram: Record<string, unknown>): Promise<Blob> {
  return (await request("/api/export/firmware.zip",
    post({ project_type: projectType, firmware, wokwi_diagram: diagram }))).blob();
}

// ── projects ────────────────────────────────────────────────────────────────
export const getCatalogueStatus = () => json<CatalogueStatus>("/api/catalogue/status");
export const listProjects = () => json<ProjectOut[]>("/api/projects");
export const getProject = (id: string) => json<ProjectDetail>(`/api/projects/${encodeURIComponent(id)}`);
/** A long request the user can stop: `requestId` goes in X-Request-Id, `signal` aborts the fetch. */
export interface Stoppable { requestId?: string; signal?: AbortSignal }
const stoppable = (body: unknown, s?: Stoppable): RequestInit => ({
  ...post(body), signal: s?.signal, headers: s?.requestId ? { "X-Request-Id": s.requestId } : undefined,
});

export const createProject = (message: string, s?: Stoppable) => json<Outcome>("/api/projects", stoppable({ message }, s));
export const postProjectMessage = (id: string, message: string, s?: Stoppable) =>
  json<Outcome>(`/api/projects/${encodeURIComponent(id)}/messages`, stoppable({ message }, s));
/** Tell the backend to stop a running request (it stops at its next step and saves nothing). */
export const cancelRequest = (requestId: string) =>
  json<{ cancelled: boolean }>(`/api/requests/${encodeURIComponent(requestId)}/cancel`, { method: "POST" });
/** URL of a cited datasheet PDF, opened at the cited page. */
export const datasheetUrl = (file: string, page?: number) =>
  `${API_URL}/api/datasheets/files/${encodeURIComponent(file)}${page ? `#page=${page}` : ""}`;
export const getProjectMessages = (id: string) =>
  json<MessageOut[]>(`/api/projects/${encodeURIComponent(id)}/messages`);
export const renameProject = (id: string, name: string) =>
  json<ProjectOut>(`/api/projects/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify({ name }) });
export async function deleteProject(id: string): Promise<void> {
  await request(`/api/projects/${encodeURIComponent(id)}`, { method: "DELETE" });
}
export const listVersions = (id: string) => json<VersionOut[]>(`/api/projects/${encodeURIComponent(id)}/versions`);
export const getVersion = (id: string, versionId: string) =>
  json<VersionOut>(`/api/projects/${encodeURIComponent(id)}/versions/${encodeURIComponent(versionId)}`);
export const restoreVersion = (id: string, versionId: string) =>
  json<VersionOut>(`/api/projects/${encodeURIComponent(id)}/versions/${encodeURIComponent(versionId)}/restore`,
    { method: "POST" });
/** Architecture views of a version: block diagram, power tree, pin map (built and stored on first request). */
export const getArchitecture = (id: string, versionId: string) =>
  json<ArchitectureViews>(`/api/projects/${encodeURIComponent(id)}/versions/${encodeURIComponent(versionId)}/architecture`);
/** Absolute URL of an artifact download (the API returns a path). */
export const artifactUrl = (path: string) => `${API_URL}${path}`;

// ── datasheet uploads ───────────────────────────────────────────────────────
export const DATASHEET_MAX_MB = 25;
export const searchComponents = (q: string) =>
  json<ComponentSummary[]>(`/api/components/search?q=${encodeURIComponent(q)}`);
export const listDatasheets = (componentId?: string) =>
  json<Datasheet[]>(`/api/datasheets${componentId ? `?component_id=${encodeURIComponent(componentId)}` : ""}`);
export const getDatasheet = (id: string) => json<Datasheet>(`/api/datasheets/${encodeURIComponent(id)}`);
export const retryDatasheet = (id: string) =>
  json<Datasheet>(`/api/datasheets/${encodeURIComponent(id)}/retry`, { method: "POST" });
export async function deleteDatasheet(id: string): Promise<void> {
  await request(`/api/datasheets/${encodeURIComponent(id)}`, { method: "DELETE" });
}
/** Upload a PDF for an existing component or a new (Tier B, unreviewed) part. */
export function uploadDatasheet(file: File, target: { componentId: string } | { newPart: NewPartIn }): Promise<Datasheet> {
  const form = new FormData();
  form.append("file", file);
  if ("componentId" in target) form.append("component_id", target.componentId);
  else form.append("new_part", JSON.stringify(target.newPart));
  return json<Datasheet>("/api/datasheets", { method: "POST", body: form });
}
export const askDatasheet = (componentId: string, question: string) =>
  json<AskResult>("/api/datasheets/ask", post({ component_id: componentId, question }));

// ── datasheet registry (curated + uploaded) ─────────────────────────────────
export interface RegistryQuery { q?: string; component_id?: string; source?: string; status?: string;
  manufacturer?: string; page?: number; page_size?: number }
export function listRegistry(query: RegistryQuery = {}): Promise<RegistryPage> {
  const params = new URLSearchParams();
  Object.entries(query).forEach(([k, v]) => { if (v !== undefined && v !== "" && v !== null) params.set(k, String(v)); });
  const qs = params.toString();
  return json<RegistryPage>(`/api/datasheets${qs ? `?${qs}` : ""}`);
}
export const getRegistryEntry = (id: string) => json<RegistryDatasheet>(`/api/datasheets/${encodeURIComponent(id)}`);
export const getDatasheetStatus = (id: string) =>
  json<Pick<RegistryDatasheet, "id" | "status" | "progress" | "error_code" | "error_message" | "page_count" | "chunk_count">>(
    `/api/datasheets/${encodeURIComponent(id)}/status`);
/** The registered PDF (inline), optionally opened at a page. */
export const registryFileUrl = (id: string, page?: number) =>
  `${API_URL}/api/datasheets/${encodeURIComponent(id)}/file${page ? `#page=${page}` : ""}`;
/** A rendered page image (PNG, cached on the server). */
export const pageImageUrl = (id: string, page: number, dpi = 80) =>
  `${API_URL}/api/datasheets/${encodeURIComponent(id)}/pages/${page}.png?dpi=${dpi}`;
export const askDatasheets = (body: { question: string; scope: "selected" | "all"; datasheet_ids?: string[];
  component_ids?: string[]; history?: { question: string; answer: string }[] }) =>
  json<AskDatasheetsResult>("/api/datasheets/ask", post(body));

/** Save a blob as a file download. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
