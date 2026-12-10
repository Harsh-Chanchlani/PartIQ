import { useCallback, useEffect, useState } from "react";
import {
  deleteProject, getAIHealth, getCatalogueStatus, getComponents, getProject, listProjects, renameProject, restoreVersion,
} from "./api";
import ArchitectureTab from "./components/ArchitectureTab";
import Chat from "./components/Chat";
import ChecksTab from "./components/ChecksTab";
import CodeTab from "./components/CodeTab";
import AskPanel from "./components/datasheets/AskPanel";
import { DatasheetsProvider, type AskPreset, type UploadPreset } from "./components/datasheets/DatasheetsContext";
import Library from "./components/datasheets/Library";
import UploadDialog from "./components/datasheets/UploadDialog";
import Viewer from "./components/datasheets/Viewer";
import { Ask, Close, PanelLeft, Upload } from "./components/Icons";
import { ResizeHandle, usePanelWidth } from "./components/ResizeHandle";
import ErrorBox from "./components/ErrorBox";
import InventoryView from "./components/InventoryView";
import PartsTab from "./components/PartsTab";
import ProjectSidebar, { ModeBadge } from "./components/ProjectSidebar";
import VersionsTab from "./components/VersionsTab";
import WiringTab from "./components/WiringTab";
import type { AIHealth, Component, DesignStatus, GenerateResponse, Outcome, ProjectDetail, ProjectOut, VersionOut } from "./types";
import { BACKUP_LABELS } from "./types";

type Mode = "describe" | "inventory";
type Tab = "parts" | "wiring" | "checks" | "code" | "architecture" | "versions";
const TABS: { id: Tab; label: string }[] = [
  { id: "parts", label: "Parts & BOM" },
  { id: "wiring", label: "Wiring" },
  { id: "checks", label: "Checks" },
  { id: "code", label: "Code" },
  { id: "architecture", label: "Architecture" },
  { id: "versions", label: "Versions" },
];

// The selected project (?project=<id>) and the Datasheets view (?view=datasheets, ?ds=<id>&page=N for the viewer)
// live in the URL, so a reload or the back button reopens them.
const params = () => new URLSearchParams(window.location.search);
const readProjectId = () => params().get("project");
const readDatasheetsOpen = () => params().get("view") === "datasheets";
const SIDEBAR_KEY = "protopilot.sidebar";
const readSidebarOpen = () => { try { return localStorage.getItem(SIDEBAR_KEY) !== "closed"; } catch { return true; } };
const readViewer = (): { id: string | null; page: number } =>
  ({ id: params().get("ds"), page: Math.max(1, parseInt(params().get("page") ?? "1", 10) || 1) });
function writeUrl(id: string | null, datasheets = false, viewer: { id: string; page: number } | null = null) {
  const url = new URL(window.location.href);
  if (id) url.searchParams.set("project", id);
  else url.searchParams.delete("project");
  if (datasheets) url.searchParams.set("view", "datasheets");
  else url.searchParams.delete("view");
  if (datasheets && viewer) { url.searchParams.set("ds", viewer.id); url.searchParams.set("page", String(viewer.page)); }
  else { url.searchParams.delete("ds"); url.searchParams.delete("page"); }
  if (url.href !== window.location.href) window.history.pushState({}, "", url);
}

type DotState = "online" | "degraded" | "offline" | "unknown";
const DOT: Record<DotState, string> = { online: "bg-pass", degraded: "bg-warn", offline: "bg-fail", unknown: "bg-sidebar-muted" };
const DOT_WORD: Record<DotState, string> = { online: "online", degraded: "slow", offline: "offline", unknown: "not configured" };
const SLOW_MS = 2500;

function Dot({ name, state, detail, model }: { name: string; state: DotState; detail: string; model?: string | null }) {
  const text = `${name}: ${DOT_WORD[state]}${detail ? ` — ${detail}` : ""}`;
  return (
    <span className="group relative flex items-center gap-1.5 text-xs text-sidebar-text" tabIndex={0} aria-label={text}>
      <span className={`h-2.5 w-2.5 rounded-full ring-2 ring-surface ${DOT[state]}`} aria-hidden />
      <span className="hidden lg:inline">{name}</span>
      {model && (
        <span className="max-w-52 truncate rounded-full bg-white/10 px-2 py-0.5 font-mono text-[11px] text-sidebar-text">{model}</span>
      )}
      <span role="tooltip" className="raised pointer-events-none invisible absolute right-0 top-full z-30 mt-2 w-64 rounded-[var(--radius-control)] border border-sand bg-surface p-2 text-xs text-ink group-hover:visible group-focus:visible">
        {text}
      </span>
    </span>
  );
}

/** Status dot for the HPC reasoning model (green online, amber slow/backup, red offline). */
function AiStatusDots() {
  const [health, setHealth] = useState<AIHealth | null>(null);
  const [down, setDown] = useState(false);

  useEffect(() => {
    let alive = true;
    const poll = () =>
      getAIHealth()
        .then((h) => { if (alive) { setHealth(h); setDown(false); } })
        .catch(() => { if (alive) setDown(true); });
    poll();
    const timer = setInterval(poll, 30_000);
    return () => { alive = false; clearInterval(timer); };
  }, []);

  let reasoning: DotState = "unknown", rDetail = "checking…";
  let model: string | null = null;  // the model answering now, shown beside the dot
  const short = (m?: string | null) => (m ?? "").replace(/^models\//, "");
  if (down) {
    reasoning = "offline"; rDetail = "cannot reach the ProtoPilot API";
  } else if (health?.mode === "mock") {
    reasoning = "unknown"; rDetail = "mock mode (no model)"; model = "mock";
  } else if (health) {
    const latency = health.primary?.latency_ms ?? null;
    if (health.ok && health.active === "fallback") {
      const name = health.fallback ? (BACKUP_LABELS[health.fallback.provider] ?? health.fallback.provider) : "backup";
      reasoning = "degraded"; rDetail = `HPC unreachable, using ${name} (${health.model})`;
      model = `${short(health.model)} (backup)`;
    } else if (health.ok) {
      reasoning = latency !== null && latency > SLOW_MS ? "degraded" : "online";
      rDetail = `HPC ${health.model}${latency !== null ? `, ${Math.round(latency)} ms` : ""}`;
      model = short(health.model);
    } else {
      reasoning = "offline"; rDetail = health.error ?? "the HPC model is not reachable";
      model = health.primary?.model ? `${short(health.primary.model)} · offline` : "offline";
    }
  }
  return (
    <div className="flex items-center gap-3" aria-label="AI status">
      <Dot name="Reasoning" state={reasoning} detail={rDetail} model={model} />
    </div>
  );
}

/** Design status in the project header: Completed (green) or Needs review (amber); nothing for other states. */
function DesignStatusBadge({ status }: { status?: DesignStatus | null }) {
  if (status === "COMPLETED") {
    return <span className="rounded bg-pass-tint px-1.5 py-0.5 text-[10px] font-medium text-pass">Completed</span>;
  }
  if (status === "NEEDS_HUMAN_REVIEW") {
    return <span className="rounded bg-warn-tint px-1.5 py-0.5 text-[10px] font-medium text-warn"
      title="Some parts or wires are AI-suggested, unresolved or fail a check: see the Architecture tab">Needs review</span>;
  }
  return null;
}

export default function App() {
  const [mode, setMode] = useState<Mode>("describe");
  const [tab, setTab] = useState<Tab>("parts");
  const [catalogue, setCatalogue] = useState<Component[]>([]);
  const [catalogueError, setCatalogueError] = useState<string | null>(null);
  const [demoOverlay, setDemoOverlay] = useState(false);

  const [projectId, setProjectId] = useState<string | null>(readProjectId);
  const [datasheetsOpen, setDatasheetsOpen] = useState(readDatasheetsOpen);
  const [viewer, setViewer] = useState(readViewer);
  const [upload, setUpload] = useState<{ open: boolean; preset?: UploadPreset }>({ open: false });
  const [ask, setAsk] = useState<{ open: boolean; preset?: AskPreset }>({ open: false });
  const [projects, setProjects] = useState<ProjectOut[]>([]);
  const [projectsError, setProjectsError] = useState<string | null>(null);
  const [detail, setDetail] = useState<ProjectDetail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [viewing, setViewing] = useState<VersionOut | null>(null); // an older version, read-only
  const [scratch, setScratch] = useState<GenerateResponse | null>(null); // unsaved "Use what I have" result
  const [restoring, setRestoring] = useState(false);
  const [selectedRef, setSelectedRef] = useState<string | null>(null); // part picked in the block / power view
  const [sidebarOpen, setSidebarOpen] = useState(readSidebarOpen);
  const askPanel = usePanelWidth("protopilot.ask.width", 448, 320);
  const chatPanel = usePanelWidth("protopilot.chat.width", Math.round(window.innerWidth * 0.3), 300, 0.6);

  const loadCatalogue = () => {
    setCatalogueError(null);
    getComponents().then(setCatalogue).catch((e: Error) => setCatalogueError(e.message));
  };
  const loadProjects = useCallback(() => {
    setProjectsError(null);
    listProjects().then(setProjects).catch((e: Error) => setProjectsError(e.message));
  }, []);
  const loadDetail = useCallback((id: string) => {
    setDetailError(null);
    getProject(id).then(setDetail).catch((e: Error) => { setDetail(null); setDetailError(e.message); });
  }, []);

  useEffect(loadCatalogue, []);
  useEffect(() => { try { localStorage.setItem(SIDEBAR_KEY, sidebarOpen ? "open" : "closed"); } catch { /* not remembered */ } }, [sidebarOpen]);
  useEffect(() => {
    // Ctrl+B / Cmd+B toggles the sidebar, as in most editors.
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "b") { e.preventDefault(); setSidebarOpen((o) => !o); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(loadProjects, [loadProjects]);
  useEffect(() => { getCatalogueStatus().then((s) => setDemoOverlay(s.demo_overlay)).catch(() => undefined); }, []);
  useEffect(() => {
    const onPop = () => { setProjectId(readProjectId()); setDatasheetsOpen(readDatasheetsOpen()); setViewer(readViewer()); };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  useEffect(() => {
    setViewing(null);
    setDetail(null);
    setSelectedRef(null);
    if (projectId) loadDetail(projectId);
  }, [projectId, loadDetail]);

  function selectProject(id: string | null) {
    writeUrl(id);
    setProjectId(id);
    setDatasheetsOpen(false);
    setScratch(null);
    setMode("describe");
    if (tab === "versions" && !id) setTab("parts");
  }

  function onCreated(outcome: Outcome) {
    selectProject(outcome.project.id);
    setTab("parts");
    loadProjects();
  }

  function onChanged() {
    if (projectId) loadDetail(projectId);
    setViewing(null);
    loadProjects();
  }

  async function onRename(id: string, name: string) {
    await renameProject(id, name);
    loadProjects();
    if (id === projectId) loadDetail(id);
  }

  async function onDelete(id: string) {
    await deleteProject(id);
    if (id === projectId) selectProject(null);
    loadProjects();
  }

  async function restoreViewed() {
    if (!projectId || !viewing) return;
    setRestoring(true);
    try {
      await restoreVersion(projectId, viewing.id);
      onChanged();
    } catch (e) {
      setDetailError((e as Error).message);
    } finally {
      setRestoring(false);
    }
  }

  function openDatasheets() {
    writeUrl(projectId, true);
    setDatasheetsOpen(true);
    setViewer({ id: null, page: 1 });
  }

  // datasheet actions shared through DatasheetsProvider (library, viewer, chat citations, Ask drawer)
  const openViewer = useCallback((id: string, page = 1) => {
    writeUrl(readProjectId(), true, { id, page });
    setDatasheetsOpen(true);
    setViewer({ id, page });
    setAsk((a) => ({ ...a, open: false }));
  }, []);
  const setViewerPage = (page: number) => {
    if (!viewer.id) return;
    writeUrl(projectId, true, { id: viewer.id, page });
    setViewer({ id: viewer.id, page });
  };
  const openUpload = useCallback((preset?: UploadPreset) => setUpload({ open: true, preset }), []);
  const openAsk = useCallback((preset?: AskPreset) => setAsk({ open: true, preset }), []);
  const closeUpload = useCallback(() => setUpload({ open: false }), []);

  const showScratch = (r: GenerateResponse) => { selectProject(null); setMode("inventory"); setScratch(r); setTab("parts"); };

  const current = detail?.version ?? null;
  const result = viewing?.result ?? (projectId ? current?.result ?? null : scratch);
  const project = detail?.project ?? null;

  return (
    <DatasheetsProvider onOpenViewer={openViewer} onOpenUpload={openUpload} onOpenAsk={openAsk}>
    <div className="flex h-full flex-col">
      <header className="flex items-center justify-between gap-4 bg-ink px-5 py-2.5">
        <div className="flex items-center gap-6">
          <button type="button" onClick={() => setSidebarOpen((o) => !o)} aria-expanded={sidebarOpen} aria-controls="project-sidebar"
            aria-label={sidebarOpen ? "Hide sidebar" : "Show sidebar"} title={`${sidebarOpen ? "Hide" : "Show"} sidebar (Ctrl+B / ⌘B)`}
            className="-mr-3 rounded-[var(--radius-control)] p-1.5 text-sidebar-text hover:bg-white/10">
            <PanelLeft size={18} />
          </button>
          <h1 className="flex items-center gap-2 text-lg font-semibold tracking-tight text-sidebar-text">
            <span className="inline-block h-3 w-3 rounded-sm bg-copper-400" aria-hidden /> ProtoPilot
          </h1>
          <div className="flex rounded-[var(--radius-control)] border border-sidebar-muted p-0.5 text-sm" role="tablist">
            {(["describe", "inventory"] as Mode[]).map((m) => (
              <button key={m} role="tab" aria-selected={mode === m} onClick={() => { setMode(m); if (datasheetsOpen) selectProject(projectId); }}
                className={`rounded-[6px] px-3 py-1 font-medium ${mode === m && !datasheetsOpen ? "bg-sidebar-text text-ink" : "text-sidebar-text hover:bg-white/10"}`}>
                {m === "describe" ? "Describe an idea" : "Use what I have"}
              </button>
            ))}
          </div>
        </div>
        <div className="flex items-center gap-3">
          <button type="button" onClick={() => openAsk({ scope: "all" })} className="btn-on-ink"><Ask size={15} /> Ask datasheets</button>
          <button type="button" onClick={() => openUpload()} className="btn-accent border border-copper-400"><Upload size={15} /> Upload datasheet</button>
          <span className="mx-1 h-6 w-px bg-sidebar-muted/40" aria-hidden />
          <AiStatusDots />
        </div>
      </header>
      {demoOverlay && (
        <div className="border-b border-warn/40 bg-warn-tint px-5 py-1.5 text-xs text-warn">
          Demo catalogue: test parts and capabilities from <code>CATALOGUE_OVERLAY</code> are mixed into the real catalogue. Do not build from parts named "Test …".
        </div>
      )}

      <main className="flex min-h-0 flex-1">
        <div className={sidebarOpen ? "flex shrink-0" : "hidden"}>
        <ProjectSidebar projects={projects} selectedId={projectId} error={projectsError} onRetry={loadProjects}
          onNew={() => { selectProject(null); setTab("parts"); }} onSelect={selectProject} onRename={onRename} onDelete={onDelete}
          datasheetsOpen={datasheetsOpen} onDatasheets={openDatasheets} />
        </div>

        {datasheetsOpen && (
          <section className={`min-w-0 flex-1 bg-bg ${viewer.id ? "flex flex-col" : "overflow-auto"}`}>
            {viewer.id
              ? <Viewer id={viewer.id} page={viewer.page} onPage={setViewerPage} onBack={openDatasheets} />
              : <Library catalogue={catalogue} />}
          </section>
        )}

        <section style={{ width: chatPanel.width }}
          className={`relative shrink-0 flex-col border-r border-sand bg-surface ${datasheetsOpen ? "hidden" : "flex"}`}>
          <ResizeHandle {...chatPanel} edge="right" label="Resize the chat panel" />
          {project && mode === "describe" && (
            <div className="flex items-center gap-2 border-b border-sand px-4 py-2 text-sm">
              <span className="truncate font-medium" title={project.name}>{project.name}</span>
              <ModeBadge mode={project.mode} />
              {project.current_version_number != null && <span className="text-xs text-ink-muted">v{project.current_version_number}</span>}
              <DesignStatusBadge status={current?.design?.status} />
            </div>
          )}
          {/* Chat stays mounted so a half-typed message survives switching modes. */}
          <div className={mode === "describe" ? "flex min-h-0 flex-1 flex-col" : "hidden"}>
            <Chat projectId={projectId} readOnly={viewing !== null} versionKey={current?.id ?? null}
              onCreated={onCreated} onChanged={onChanged} />
          </div>
          {mode === "inventory" && (
            <InventoryView catalogue={catalogue} catalogueError={catalogueError}
              onRetryCatalogue={loadCatalogue} onResult={showScratch} />
          )}
        </section>

        <section className={`min-w-0 flex-1 flex-col ${datasheetsOpen ? "hidden" : "flex"}`}>
          <nav className="flex gap-1 border-b border-sand bg-surface px-4" role="tablist">
            {TABS.map((t) => (
              <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}
                className={`-mb-px border-b-2 px-3 py-2.5 text-sm ${tab === t.id
                  ? "border-copper font-medium text-ink" : "border-transparent text-ink-muted hover:text-ink"}`}>
                {t.label}
              </button>
            ))}
          </nav>
          {viewing && (
            <div className="flex items-center justify-between gap-3 border-b border-warn/40 bg-warn-tint px-5 py-2 text-sm text-warn">
              <span>Viewing version {viewing.version_number} (read-only): {viewing.change_summary}</span>
              <span className="flex gap-2">
                <button onClick={() => void restoreViewed()} disabled={restoring}
                  className="rounded-lg bg-brand px-3 py-1 text-white hover:bg-brand-hover disabled:bg-disabled disabled:text-ink-muted disabled:border-transparent">
                  {restoring ? "Restoring…" : "Restore"}
                </button>
                <button onClick={() => setViewing(null)} className="rounded-lg border border-warn/40 bg-surface px-3 py-1 hover:bg-warn-tint">
                  Back to current
                </button>
              </span>
            </div>
          )}
          {!projectId && scratch && (
            <div className="border-b border-sand bg-bg px-5 py-1.5 text-xs text-ink-muted">
              Unsaved result from "Use what I have". Describe it in the chat to save it as a project.
            </div>
          )}
          <div className="min-h-0 flex-1 overflow-auto p-5">
            {detailError ? (
              <ErrorBox message={detailError} onRetry={() => projectId && loadDetail(projectId)} />
            ) : tab === "versions" ? (
              projectId
                ? <VersionsTab projectId={projectId} currentVersionId={current?.id ?? null} viewingId={viewing?.id ?? null}
                    onView={(v) => setViewing(v.id === current?.id ? null : v)} onRestored={onChanged} />
                : <p className="text-sm text-ink-muted">Open or create a project to see its versions.</p>
            ) : !result ? (
              <div className="flex h-full items-center justify-center text-sm text-ink-muted">
                {projectId && detail && !current
                  ? "Answer the questions in the chat to generate version 1."
                  : projectId ? "Loading project…" : "Describe a project or pick the parts you own to see results here."}
              </div>
            ) : tab === "parts" ? <PartsTab result={result} catalogue={catalogue} selectedRef={selectedRef} />
              : tab === "wiring" ? <WiringTab result={result} catalogue={catalogue} selectedRef={selectedRef} />
              : tab === "checks" ? <ChecksTab checks={result.checks} />
              : tab === "architecture" ? (
                <ArchitectureTab result={result} catalogue={catalogue} projectId={projectId}
                  versionId={viewing?.id ?? current?.id ?? null} selectedRef={selectedRef}
                  onSelectRef={setSelectedRef} onShowTab={setTab} />
              )
              : <CodeTab result={result} />}
          </div>
        </section>
      </main>

      <UploadDialog open={upload.open} preset={upload.preset} catalogue={catalogue} onClose={closeUpload} />
      {ask.open && (
        <div className="fixed inset-0 z-30 flex justify-end bg-ink/30" onMouseDown={(e) => { if (e.target === e.currentTarget) setAsk({ open: false }); }}
          onKeyDown={(e) => { if (e.key === "Escape") setAsk({ open: false }); }}>
          <aside role="dialog" aria-modal="true" aria-labelledby="ask-title" className="raised relative flex h-full max-w-full flex-col bg-surface" style={{ width: askPanel.width }}>
            <ResizeHandle {...askPanel} label="Resize the Ask datasheets panel" />
            <header className="flex items-center justify-between border-b border-sand bg-copper-tint px-4 py-3">
              <h2 id="ask-title" className="flex items-center gap-2 font-semibold"><Ask size={18} className="text-copper-700" /> Ask datasheets</h2>
              <button type="button" onClick={() => setAsk({ open: false })} className="btn-ghost p-1" aria-label="Close"><Close /></button>
            </header>
            <div className="min-h-0 flex-1"><AskPanel defaultScope={ask.preset?.scope === "selected" ? "selected" : "all"} /></div>
          </aside>
        </div>
      )}
    </div>
    </DatasheetsProvider>
  );
}
