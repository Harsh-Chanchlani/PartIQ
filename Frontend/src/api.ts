// Typed fetch helpers for the ProtoPilot API. Errors are {error_code, message}.
import type {
  AIHealth, AskResult, BomLine, CatalogueStatus, ChatTurn, Component, ComponentSummary, Datasheet, FromChatResponse,
  GenerateResponse, MessageOut, NewPartIn, Outcome, ProjectDetail, ProjectOut, ProjectSuggestion, ProjectType,
  Requirements, VersionOut,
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
  } catch {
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
export const createProject = (message: string) => json<Outcome>("/api/projects", post({ message }));
export const postProjectMessage = (id: string, message: string) =>
  json<Outcome>(`/api/projects/${encodeURIComponent(id)}/messages`, post({ message }));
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

/** Save a blob as a file download. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
