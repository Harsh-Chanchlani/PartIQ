import { useCallback, useEffect, useState } from "react";
import {
  deleteProject, getAIHealth, getCatalogueStatus, getComponents, getProject, listProjects, renameProject, restoreVersion,
} from "./api";
import ArchitectureTab from "./components/ArchitectureTab";
import Chat from "./components/Chat";
import ChecksTab from "./components/ChecksTab";
import CodeTab from "./components/CodeTab";
import DatasheetsView from "./components/DatasheetsView";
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

// The selected project (?project=<id>) and the Datasheets view (?view=datasheets) live in the URL,
// so a reload reopens them.
const readProjectId = () => new URLSearchParams(window.location.search).get("project");
const readDatasheetsOpen = () => new URLSearchParams(window.location.search).get("view") === "datasheets";
function writeUrl(id: string | null, datasheets = false) {
  const url = new URL(window.location.href);
  if (id) url.searchParams.set("project", id);
  else url.searchParams.delete("project");
  if (datasheets) url.searchParams.set("view", "datasheets");
  else url.searchParams.delete("view");
  if (url.href !== window.location.href) window.history.pushState({}, "", url);
}

function StatusDot() {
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

  let colour = "bg-slate-300", label = "Checking AI…";
  if (down) { colour = "bg-red-500"; label = "API unreachable"; }
  else if (health?.mode === "mock") { colour = "bg-slate-400"; label = "AI: mock mode"; }
  else if (health?.ok && health.active === "fallback") {
    colour = "bg-amber-500";
    const used = health.fallback ? ` · ${health.fallback.requests_today}/${health.fallback.limit} today` : "";
    const name = health.fallback ? (BACKUP_LABELS[health.fallback.provider] ?? health.fallback.provider) : "LLM";
    label = `AI: backup ${name} (${health.model})${used}`;
  }
  else if (health?.ok) { colour = "bg-emerald-500"; label = `AI: HPC (${health.model})`; }
  else if (health) {
    colour = "bg-red-500";
    const backup = health.fallback?.enabled && health.fallback.error ? `; backup: ${health.fallback.error}` : "";
    label = `AI down: ${health.error ?? "unknown error"}${backup}`;
  }

  return (
    <span className="flex items-center gap-2 text-xs text-slate-500" title={label}>
      <span className={`h-2.5 w-2.5 rounded-full ${colour}`} aria-hidden />
      {label}
    </span>
  );
}

/** Design status in the project header: Completed (green) or Needs review (amber); nothing for other states. */
function DesignStatusBadge({ status }: { status?: DesignStatus | null }) {
  if (status === "COMPLETED") {
    return <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-medium text-emerald-800">Completed</span>;
  }
  if (status === "NEEDS_HUMAN_REVIEW") {
    return <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-900"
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
  const [projects, setProjects] = useState<ProjectOut[]>([]);
  const [projectsError, setProjectsError] = useState<string | null>(null);
  const [detail, setDetail] = useState<ProjectDetail | null>(null);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [viewing, setViewing] = useState<VersionOut | null>(null); // an older version, read-only
  const [scratch, setScratch] = useState<GenerateResponse | null>(null); // unsaved "Use what I have" result
  const [restoring, setRestoring] = useState(false);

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
  useEffect(loadProjects, [loadProjects]);
  useEffect(() => { getCatalogueStatus().then((s) => setDemoOverlay(s.demo_overlay)).catch(() => undefined); }, []);
  useEffect(() => {
    const onPop = () => { setProjectId(readProjectId()); setDatasheetsOpen(readDatasheetsOpen()); };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);
  useEffect(() => {
    setViewing(null);
    setDetail(null);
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
  }

  const showScratch = (r: GenerateResponse) => { selectProject(null); setMode("inventory"); setScratch(r); setTab("parts"); };

  const current = detail?.version ?? null;
  const result = viewing?.result ?? (projectId ? current?.result ?? null : scratch);
  const project = detail?.project ?? null;

  return (
    <div className="flex h-full flex-col">
      <header className="flex items-center justify-between border-b border-slate-200 bg-white px-5 py-3">
        <div className="flex items-center gap-6">
          <h1 className="text-lg font-semibold tracking-tight">ProtoPilot</h1>
          <div className="flex rounded-md border border-slate-200 p-0.5 text-sm" role="tablist">
            {(["describe", "inventory"] as Mode[]).map((m) => (
              <button key={m} role="tab" aria-selected={mode === m} onClick={() => setMode(m)}
                className={`rounded px-3 py-1 ${mode === m ? "bg-slate-800 text-white" : "text-slate-600 hover:bg-slate-100"}`}>
                {m === "describe" ? "Describe an idea" : "Use what I have"}
              </button>
            ))}
          </div>
        </div>
        <StatusDot />
      </header>
      {demoOverlay && (
        <div className="border-b border-amber-200 bg-amber-50 px-5 py-1.5 text-xs text-amber-900">
          Demo catalogue: test parts and capabilities from <code>CATALOGUE_OVERLAY</code> are mixed into the real catalogue. Do not build from parts named "Test …".
        </div>
      )}

      <main className="flex min-h-0 flex-1">
        <ProjectSidebar projects={projects} selectedId={projectId} error={projectsError} onRetry={loadProjects}
          onNew={() => { selectProject(null); setTab("parts"); }} onSelect={selectProject} onRename={onRename} onDelete={onDelete}
          datasheetsOpen={datasheetsOpen} onDatasheets={openDatasheets} />

        {datasheetsOpen && (
          <section className="min-w-0 flex-1 overflow-auto bg-slate-50">
            <DatasheetsView catalogue={catalogue} />
          </section>
        )}

        <section className={`w-[34%] min-w-0 flex-col border-r border-slate-200 bg-white ${datasheetsOpen ? "hidden" : "flex"}`}>
          {project && mode === "describe" && (
            <div className="flex items-center gap-2 border-b border-slate-200 px-4 py-2 text-sm">
              <span className="truncate font-medium" title={project.name}>{project.name}</span>
              <ModeBadge mode={project.mode} />
              {project.current_version_number != null && <span className="text-xs text-slate-500">v{project.current_version_number}</span>}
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
          <nav className="flex gap-1 border-b border-slate-200 bg-white px-4" role="tablist">
            {TABS.map((t) => (
              <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}
                className={`-mb-px border-b-2 px-3 py-2.5 text-sm ${tab === t.id
                  ? "border-slate-800 font-medium text-slate-900" : "border-transparent text-slate-500 hover:text-slate-800"}`}>
                {t.label}
              </button>
            ))}
          </nav>
          {viewing && (
            <div className="flex items-center justify-between gap-3 border-b border-amber-200 bg-amber-50 px-5 py-2 text-sm text-amber-900">
              <span>Viewing version {viewing.version_number} (read-only): {viewing.change_summary}</span>
              <span className="flex gap-2">
                <button onClick={() => void restoreViewed()} disabled={restoring}
                  className="rounded-md bg-slate-800 px-3 py-1 text-white hover:bg-slate-700 disabled:opacity-50">
                  {restoring ? "Restoring…" : "Restore"}
                </button>
                <button onClick={() => setViewing(null)} className="rounded-md border border-amber-300 bg-white px-3 py-1 hover:bg-amber-100">
                  Back to current
                </button>
              </span>
            </div>
          )}
          {!projectId && scratch && (
            <div className="border-b border-slate-200 bg-slate-50 px-5 py-1.5 text-xs text-slate-500">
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
                : <p className="text-sm text-slate-500">Open or create a project to see its versions.</p>
            ) : !result ? (
              <div className="flex h-full items-center justify-center text-sm text-slate-400">
                {projectId && detail && !current
                  ? "Answer the questions in the chat to generate version 1."
                  : projectId ? "Loading project…" : "Describe a project or pick the parts you own to see results here."}
              </div>
            ) : tab === "parts" ? <PartsTab result={result} catalogue={catalogue} />
              : tab === "wiring" ? <WiringTab result={result} catalogue={catalogue} />
              : tab === "checks" ? <ChecksTab checks={result.checks} />
              : tab === "architecture" ? <ArchitectureTab result={result} catalogue={catalogue} />
              : <CodeTab result={result} />}
          </div>
        </section>
      </main>
    </div>
  );
}
