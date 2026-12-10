import { useEffect, useRef, useState } from "react";
import type { ProjectOut } from "../types";
import { useDatasheetsOptional } from "./datasheets/DatasheetsContext";
import ErrorBox from "./ErrorBox";
import { FileText, Plus } from "./Icons";

interface Props {
  projects: ProjectOut[];
  selectedId: string | null;
  error: string | null;
  onRetry: () => void;
  onNew: () => void;
  onSelect: (id: string) => void;
  onRename: (id: string, name: string) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
  datasheetsOpen: boolean;
  onDatasheets: () => void;
}

export function ModeBadge({ mode }: { mode: ProjectOut["mode"] }) {
  const base = "rounded-full px-1.5 py-0.5 text-[10px] font-medium";
  if (!mode) return <span className={`${base} bg-sand-soft text-ink-muted`}>draft</span>;
  if (mode === "agent") {
    return <span className={`${base} bg-proposed-tint text-proposed`}
      title="Planned, chosen and wired by the AI design agent; every part and wire carries a trust label">AI agent</span>;
  }
  const dynamic = mode === "dynamic";
  return (
    <span className={`${base} ${dynamic ? "bg-sand-soft text-ink" : "bg-brand-tint text-brand"}`}
      title={dynamic ? "Built from capabilities and wiring recipes (no firmware)" : "Verified template project"}>
      {dynamic ? "Dynamic" : "Template"}
    </span>
  );
}

function ago(iso: string): string {
  const seconds = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}

function ProjectRow({ project, selected, onSelect, onRename, onDelete }: {
  project: ProjectOut; selected: boolean; onSelect: () => void;
  onRename: (name: string) => Promise<void>; onDelete: () => Promise<void>;
}) {
  const [menu, setMenu] = useState(false);
  const [editing, setEditing] = useState(false);
  const [name, setName] = useState(project.name);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!menu) return;
    const close = (e: MouseEvent) => { if (!menuRef.current?.contains(e.target as Node)) setMenu(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [menu]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try { await action(); setEditing(false); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }

  return (
    <li className={`group relative rounded-[var(--radius-control)] border-l-[3px] ${selected ? "border-copper-400 bg-white/10" : "border-transparent hover:bg-white/5"}`}>
      {editing ? (
        <form className="flex gap-1 p-2" onSubmit={(e) => { e.preventDefault(); if (name.trim()) void run(() => onRename(name.trim())); }}>
          <input autoFocus value={name} onChange={(e) => setName(e.target.value)} maxLength={120} disabled={busy}
            onKeyDown={(e) => { if (e.key === "Escape") setEditing(false); }}
            className="min-w-0 flex-1 rounded border border-sand-strong bg-surface px-1.5 py-0.5 text-sm text-ink" />
          <button type="submit" disabled={busy || !name.trim()} className="rounded px-1.5 text-xs text-sidebar-text disabled:text-sidebar-muted">Save</button>
        </form>
      ) : (
        <button onClick={onSelect} className="block w-full px-2 py-2 pr-7 text-left" aria-current={selected}>
          <span className={`block truncate text-sm font-medium ${selected ? "text-white" : "text-sidebar-text"}`} title={project.name}>{project.name}</span>
          <span className="mt-0.5 flex items-center gap-1.5 text-[11px] text-sidebar-muted">
            <ModeBadge mode={project.mode} />
            {project.current_version_number != null && <span>v{project.current_version_number}</span>}
            <span>· {ago(project.updated_at)}</span>
          </span>
        </button>
      )}
      {!editing && (
        <div ref={menuRef} className="absolute right-1 top-1.5">
          <button aria-label={`Actions for ${project.name}`} onClick={() => setMenu((m) => !m)}
            className="rounded px-1.5 text-sidebar-muted opacity-0 hover:bg-white/10 hover:text-sidebar-text focus:opacity-100 group-hover:opacity-100">
            …
          </button>
          {menu && (
            <div className="raised absolute right-0 z-20 mt-1 w-28 rounded-[var(--radius-control)] border border-sand bg-surface py-1 text-sm" role="menu">
              <button role="menuitem" className="block w-full px-3 py-1 text-left text-ink hover:bg-sand-soft"
                onClick={() => { setMenu(false); setName(project.name); setEditing(true); }}>Rename</button>
              <button role="menuitem" className="block w-full px-3 py-1 text-left text-fail hover:bg-fail-tint"
                onClick={() => { setMenu(false); if (confirm(`Delete "${project.name}"?`)) void run(onDelete); }}>Delete</button>
            </div>
          )}
        </div>
      )}
      {error && <p className="px-2 pb-2 text-xs text-copper-400">{error}</p>}
    </li>
  );
}

export default function ProjectSidebar({ projects, selectedId, error, onRetry, onNew, onSelect, onRename, onDelete,
                                         datasheetsOpen, onDatasheets }: Props) {
  const datasheets = useDatasheetsOptional();
  const count = datasheets?.registry.filter((r) => r.status === "DONE").length;
  return (
    <aside id="project-sidebar" className="flex w-60 shrink-0 flex-col bg-ink" aria-label="Projects and datasheets">
      <div className="space-y-1 p-3">
        <button onClick={onNew} className="btn-primary w-full justify-start"><Plus size={15} /> New project</button>
        <button onClick={onDatasheets} aria-current={datasheetsOpen ? "page" : undefined}
          className={`flex w-full items-center gap-2 rounded-[var(--radius-control)] border-l-[3px] px-3 py-1.5 text-left text-sm font-medium ${datasheetsOpen
            ? "border-copper-400 bg-white/10 text-white" : "border-transparent text-sidebar-text hover:bg-white/5"}`}>
          <FileText size={15} className={datasheetsOpen ? "text-copper-400" : "text-sidebar-muted"} />
          <span className="flex-1">Datasheets</span>
          {count !== undefined && (
            <span className="nums rounded-full bg-white/10 px-2 text-xs text-sidebar-text" aria-label={`${count} indexed datasheets`}>{count}</span>
          )}
        </button>
      </div>
      <h2 className="px-4 pb-1 pt-2 text-xs font-medium uppercase tracking-wide text-sidebar-muted">Projects</h2>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        {error && <ErrorBox message={error} onRetry={onRetry} />}
        {!error && projects.length === 0 && <p className="px-2 py-2 text-xs text-sidebar-muted">No saved projects yet.</p>}
        <ul className="space-y-0.5">
          {projects.map((p) => (
            <ProjectRow key={p.id} project={p} selected={!datasheetsOpen && p.id === selectedId} onSelect={() => onSelect(p.id)}
              onRename={(name) => onRename(p.id, name)} onDelete={() => onDelete(p.id)} />
          ))}
        </ul>
      </div>
    </aside>
  );
}
