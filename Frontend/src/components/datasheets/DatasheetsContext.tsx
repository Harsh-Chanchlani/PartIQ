/**
 * App-wide datasheet actions, so any view (library, chat citations, Parts tab) can open the viewer at a page,
 * the upload dialog or the Ask drawer. Also holds the registry list (for file-name → id lookups and the sidebar
 * count) and the per-session Q&A history (sessionStorage; never saved to projects).
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { API_URL, listRegistry } from "../../api";
import type { AskCitation, RegistryDatasheet } from "../../types";

export interface ViewerTarget { id?: string; file?: string; page?: number }
export interface UploadPreset { componentId?: string; componentName?: string }
export interface AskPreset { scope?: "this" | "selected" | "all"; datasheetIds?: string[] }

export interface AskTurn {
  key: string; // scope key: "all" | "ds:<id>" | "sel:<ids>"
  question: string;
  answer: string;
  citations: AskCitation[];
  servedBy: string | null;
  llmOffline: boolean;
  noAnswer: boolean;
  at: number;
}

interface Ctx {
  registry: RegistryDatasheet[];
  registryError: string | null;
  refreshRegistry: () => void;
  idForFile: (file: string) => string | undefined;
  openViewer: (target: ViewerTarget) => void;
  openUpload: (preset?: UploadPreset) => void;
  openAsk: (preset?: AskPreset) => void;
  history: AskTurn[];
  addTurn: (turn: AskTurn) => void;
  clearHistory: (key: string) => void;
}

const DatasheetsCtx = createContext<Ctx | null>(null);
const HISTORY_KEY = "protopilot.ask-history";

function loadHistory(): AskTurn[] {
  try { return JSON.parse(sessionStorage.getItem(HISTORY_KEY) ?? "[]") as AskTurn[]; } catch { return []; }
}

export function DatasheetsProvider({ children, onOpenViewer, onOpenUpload, onOpenAsk }: {
  children: ReactNode;
  onOpenViewer: (id: string, page?: number) => void;
  onOpenUpload: (preset?: UploadPreset) => void;
  onOpenAsk: (preset?: AskPreset) => void;
}) {
  const [registry, setRegistry] = useState<RegistryDatasheet[]>([]);
  const [registryError, setRegistryError] = useState<string | null>(null);
  const [history, setHistory] = useState<AskTurn[]>(loadHistory);

  const refreshRegistry = useCallback(() => {
    listRegistry({ page_size: 200 })
      .then((p) => { setRegistry(p.items); setRegistryError(null); })
      .catch((e: Error) => setRegistryError(e.message));
  }, []);
  useEffect(refreshRegistry, [refreshRegistry]);

  useEffect(() => {
    try { sessionStorage.setItem(HISTORY_KEY, JSON.stringify(history.slice(-60))); } catch { /* private mode */ }
  }, [history]);

  const byFile = useMemo(() => new Map(registry.map((r) => [r.file_name, r.id])), [registry]);
  const idForFile = useCallback((file: string) => byFile.get(file), [byFile]);

  const value = useMemo<Ctx>(() => ({
    registry, registryError, refreshRegistry, idForFile,
    openViewer: ({ id, file, page }) => {
      const resolved = id ?? (file ? byFile.get(file) : undefined);
      if (resolved) onOpenViewer(resolved, page);
      else if (file) window.open(`${API_URL}/api/datasheets/files/${encodeURIComponent(file)}${page ? `#page=${page}` : ""}`, "_blank", "noopener");
    },
    openUpload: onOpenUpload,
    openAsk: onOpenAsk,
    history,
    addTurn: (turn) => setHistory((h) => [...h, turn]),
    clearHistory: (key) => setHistory((h) => h.filter((t) => t.key !== key)),
  }), [registry, registryError, refreshRegistry, idForFile, byFile, onOpenViewer, onOpenUpload, onOpenAsk, history]);

  return <DatasheetsCtx.Provider value={value}>{children}</DatasheetsCtx.Provider>;
}

export function useDatasheets(): Ctx {
  const ctx = useContext(DatasheetsCtx);
  if (!ctx) throw new Error("useDatasheets outside DatasheetsProvider");
  return ctx;
}

/** Context or null (components that also render outside the provider, e.g. in tests). */
export const useDatasheetsOptional = () => useContext(DatasheetsCtx);
