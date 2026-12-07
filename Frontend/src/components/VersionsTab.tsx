import { useEffect, useState } from "react";
import { getVersion, listVersions, restoreVersion } from "../api";
import type { VersionOut } from "../types";
import ErrorBox from "./ErrorBox";

interface Props {
  projectId: string;
  currentVersionId: string | null;
  viewingId: string | null;
  onView: (version: VersionOut) => void;
  onRestored: () => void;
}

const BADGE: Record<VersionOut["status"], string> = {
  CURRENT: "bg-emerald-100 text-emerald-800",
  SUPERSEDED: "bg-slate-100 text-slate-600",
  FAILED: "bg-red-100 text-red-800",
};

export default function VersionsTab({ projectId, currentVersionId, viewingId, onView, onRestored }: Props) {
  const [versions, setVersions] = useState<VersionOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

  const load = () => {
    setError(null);
    listVersions(projectId).then((v) => setVersions([...v].reverse())).catch((e: Error) => setError(e.message));
  };
  useEffect(load, [projectId, currentVersionId]);

  async function act(id: string, action: () => Promise<void>) {
    setBusy(id);
    setError(null);
    try { await action(); } catch (e) { setError((e as Error).message); } finally { setBusy(null); }
  }

  if (error) return <ErrorBox message={error} onRetry={load} />;
  if (!versions) return <p className="text-sm text-slate-400">Loading versions…</p>;
  if (versions.length === 0) return <p className="text-sm text-slate-500">No versions yet: answer the questions in the chat first.</p>;

  return (
    <ol className="relative space-y-3 border-l border-slate-200 pl-5">
      {versions.map((v) => (
        <li key={v.id} className={`relative rounded-lg border bg-white p-3 ${v.id === viewingId ? "border-slate-800" : "border-slate-200"}`}>
          <span className={`absolute -left-[27px] top-4 h-3 w-3 rounded-full border-2 border-white ${v.status === "CURRENT" ? "bg-emerald-500" : v.status === "FAILED" ? "bg-red-500" : "bg-slate-300"}`} />
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <span className="font-mono text-sm font-semibold">v{v.version_number}</span>
                <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${BADGE[v.status]}`}>{v.status.toLowerCase()}</span>
                {v.id === viewingId && <span className="text-[11px] text-slate-500">viewing</span>}
              </div>
              <p className="mt-1 text-sm text-slate-700">{v.change_summary || "—"}</p>
              <p className="text-xs text-slate-400">{new Date(v.created_at).toLocaleString()}</p>
            </div>
            <div className="flex shrink-0 gap-2">
              <button disabled={v.status === "FAILED" || busy !== null}
                onClick={() => void act(v.id, async () => onView(await getVersion(projectId, v.id)))}
                className="rounded-md border border-slate-300 bg-white px-3 py-1 text-sm hover:bg-slate-50 disabled:opacity-40">
                {busy === v.id ? "Loading…" : "View"}
              </button>
              <button disabled={v.status !== "SUPERSEDED" || busy !== null}
                title="Creates a new version copied from this one (later versions are kept)"
                onClick={() => void act(v.id, async () => { await restoreVersion(projectId, v.id); onRestored(); })}
                className="rounded-md bg-slate-800 px-3 py-1 text-sm text-white hover:bg-slate-700 disabled:opacity-40">
                Restore
              </button>
            </div>
          </div>
        </li>
      ))}
    </ol>
  );
}
