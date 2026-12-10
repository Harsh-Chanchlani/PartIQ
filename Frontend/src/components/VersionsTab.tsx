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
  CURRENT: "bg-pass-tint text-pass",
  SUPERSEDED: "bg-sand-soft text-ink-muted",
  FAILED: "bg-fail-tint text-fail",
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
  if (!versions) return <p className="text-sm text-ink-muted">Loading versions…</p>;
  if (versions.length === 0) return <p className="text-sm text-ink-muted">No versions yet: answer the questions in the chat first.</p>;

  return (
    <ol className="relative space-y-3 border-l border-sand pl-5">
      {versions.map((v) => (
        <li key={v.id} className={`relative rounded-xl border bg-surface p-3 ${v.id === viewingId ? "border-ink" : "border-sand"}`}>
          <span className={`absolute -left-[27px] top-4 h-3 w-3 rounded-full border-2 border-surface ${v.status === "CURRENT" ? "bg-pass" : v.status === "FAILED" ? "bg-fail" : "bg-sand-strong"}`} />
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <span className="font-mono text-sm font-semibold">v{v.version_number}</span>
                <span className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${BADGE[v.status]}`}>{v.status.toLowerCase()}</span>
                {v.id === viewingId && <span className="text-[11px] text-ink-muted">viewing</span>}
              </div>
              <p className="mt-1 text-sm text-ink">{v.change_summary || "—"}</p>
              <p className="text-xs text-ink-muted">{new Date(v.created_at).toLocaleString()}</p>
            </div>
            <div className="flex shrink-0 gap-2">
              <button disabled={v.status === "FAILED" || busy !== null}
                onClick={() => void act(v.id, async () => onView(await getVersion(projectId, v.id)))}
                className="rounded-lg border border-sand-strong bg-surface px-3 py-1 text-sm hover:bg-bg disabled:bg-disabled disabled:text-ink-muted disabled:border-transparent">
                {busy === v.id ? "Loading…" : "View"}
              </button>
              <button disabled={v.status !== "SUPERSEDED" || busy !== null}
                title="Creates a new version copied from this one (later versions are kept)"
                onClick={() => void act(v.id, async () => { await restoreVersion(projectId, v.id); onRestored(); })}
                className="rounded-lg bg-brand px-3 py-1 text-sm text-white hover:bg-brand-hover disabled:bg-disabled disabled:text-ink-muted disabled:border-transparent">
                Restore
              </button>
            </div>
          </div>
        </li>
      ))}
    </ol>
  );
}
