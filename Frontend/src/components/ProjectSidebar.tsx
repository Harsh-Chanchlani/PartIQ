import { useEffect, useRef, useState } from "react";
import type { ProjectOut } from "../types";
import ErrorBox from "./ErrorBox";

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
  if (!mode) return <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">draft</span>;
  if (mode === "agent") {
    return (
      <span className="rounded bg-indigo-100 px-1.5 py-0.5 text-[10px] font-medium text-indigo-800"
        title="Planned, chosen and wired by the AI design agent; every part and wire carries a trust label">AI agent</span>
    );
  }
  const dynamic = mode === "dynamic";
  return (
    <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${dynamic ? "bg-violet-100 text-violet-800" : "bg-sky-100 text-sky-800"}`}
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
    <li className={`group relative rounded-md ${selected ? "bg-slate-100" : "hover:bg-slate-50"}`}>
      {editing ? (
        <form className="flex gap-1 p-2" onSubmit={(e) => { e.preventDefault(); if (name.trim()) void run(() => onRename(name.trim())); }}>
          <input autoFocus value={name} onChange={(e) => setName(e.target.value)} maxLength={120} disabled={busy}
            onKeyDown={(e) => { if (e.key === "Escape") setEditing(false); }}
            className="min-w-0 flex-1 rounded border border-slate-300 px-1.5 py-0.5 text-sm focus:border-slate-500 focus:outline-none" />
          <button type="submit" disabled={busy || !name.trim()} className="text-xs text-slate-700 disabled:opacity-40">Save</button>
        </form>
      ) : (
        <button onClick={onSelect} className="block w-full px-2 py-2 pr-7 text-left" aria-current={selected}>
          <span className="block truncate text-sm font-medium text-slate-800" title={project.name}>{project.name}</span>
          <span className="mt-0.5 flex items-center gap-1.5 text-[11px] text-slate-500">
            <ModeBadge mode={project.mode} />
            {project.current_version_number != null && <span>v{project.current_version_number}</span>}
            <span>· {ago(project.updated_at)}</span>
          </span>
        </button>
      )}
      {!editing && (
        <div ref={menuRef} className="absolute right-1 top-1.5">
          <button aria-label={`Actions for ${project.name}`} onClick={() => setMenu((m) => !m)}
            className="rounded px-1.5 text-slate-400 opacity-0 hover:bg-slate-200 hover:text-slate-700 focus:opacity-100 group-hover:opacity-100">
            …
          </button>
          {menu && (
            <div className="absolute right-0 z-20 mt-1 w-28 rounded-md border border-slate-200 bg-white py-1 text-sm shadow-lg" role="menu">
              <button role="menuitem" className="block w-full px-3 py-1 text-left hover:bg-slate-50"
                onClick={() => { setMenu(false); setName(project.name); setEditing(true); }}>Rename</button>
              <button role="menuitem" className="block w-full px-3 py-1 text-left text-red-700 hover:bg-red-50"
                onClick={() => { setMenu(false); if (confirm(`Delete "${project.name}"?`)) void run(onDelete); }}>Delete</button>
            </div>
          )}
        </div>
      )}
      {error && <p className="px-2 pb-2 text-xs text-red-700">{error}</p>}
    </li>
  );
}

export default function ProjectSidebar({ projects, selectedId, error, onRetry, onNew, onSelect, onRename, onDelete,
                                         datasheetsOpen, onDatasheets }: Props) {
  return (
    <aside className="flex w-60 shrink-0 flex-col border-r border-slate-200 bg-white">
      <div className="p-3">
        <button onClick={onNew}
          className="w-full rounded-md bg-slate-800 px-3 py-1.5 text-sm font-medium text-white hover:bg-slate-700">
          + New project
        </button>
        <button onClick={onDatasheets} aria-current={datasheetsOpen}
          className={`mt-2 w-full rounded-md px-3 py-1.5 text-left text-sm ${datasheetsOpen ? "bg-slate-100 font-medium text-slate-900" : "text-slate-600 hover:bg-slate-50"}`}>
          Datasheets
        </button>
      </div>
      <h2 className="px-4 pb-1 text-xs font-medium uppercase tracking-wide text-slate-500">Projects</h2>
      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
        {error && <ErrorBox message={error} onRetry={onRetry} />}
        {!error && projects.length === 0 && <p className="px-2 py-2 text-xs text-slate-400">No saved projects yet.</p>}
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
