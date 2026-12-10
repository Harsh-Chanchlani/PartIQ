/** Datasheet library: search + filters over the registry (curated and uploaded), status badges, open → viewer. */
import { useEffect, useMemo, useState } from "react";
import { listRegistry } from "../../api";
import type { Component, RegistryDatasheet } from "../../types";
import ErrorBox from "../ErrorBox";
import { Ask, FileText, Search, Upload } from "../Icons";
import { IndexBadge } from "../StatusBadge";
import { useDatasheets } from "./DatasheetsContext";

const ACTIVE = new Set(["QUEUED", "EXTRACTING", "EMBEDDING"]);

export default function Library({ catalogue }: { catalogue: Component[] }) {
  const { openViewer, openUpload, openAsk, refreshRegistry } = useDatasheets();
  const [q, setQ] = useState("");
  const [componentId, setComponentId] = useState("");
  const [manufacturer, setManufacturer] = useState("");
  const [source, setSource] = useState("");
  const [status, setStatus] = useState("");
  const [rows, setRows] = useState<RegistryDatasheet[] | null>(null);
  const [total, setTotal] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    let alive = true;
    const timer = setTimeout(() => {
      listRegistry({ q, component_id: componentId, manufacturer, source, status, page_size: 200 })
        .then((p) => { if (alive) { setRows(p.items); setTotal(p.total); setError(null); } })
        .catch((e: Error) => { if (alive) setError(e.message); });
    }, 200);
    return () => { alive = false; clearTimeout(timer); };
  }, [q, componentId, manufacturer, source, status, tick]);

  // uploads in progress: refresh every 2 s until they finish
  const busy = rows?.some((r) => ACTIVE.has(r.status)) ?? false;
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(() => { setTick((t) => t + 1); refreshRegistry(); }, 2000);
    return () => clearInterval(timer);
  }, [busy, refreshRegistry]);

  const linked = useMemo(() => [...catalogue].sort((a, b) => a.name.localeCompare(b.name)), [catalogue]);
  const names = useMemo(() => new Map(catalogue.map((c) => [c.id, c.name])), [catalogue]);
  const filtered = q || componentId || manufacturer || source || status;
  const empty = rows !== null && total === 0 && !filtered;

  return (
    <div className="mx-auto max-w-6xl space-y-5 p-6">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">Datasheets</h1>
          <p className="text-sm text-ink-muted">Every datasheet the assistant can search and cite: the curated set and your uploads.</p>
        </div>
        <div className="flex gap-2">
          <button type="button" onClick={() => openAsk({ scope: "all" })} className="btn-secondary"><Ask size={15} /> Ask datasheets</button>
          <button type="button" onClick={() => openUpload()} className="btn-accent"><Upload size={15} /> Upload datasheet</button>
        </div>
      </header>

      {empty ? (
        <div className="card flex flex-col items-center gap-3 px-6 py-14 text-center">
          <Upload size={36} className="text-copper" />
          <h2 className="text-lg font-semibold">No datasheets are indexed yet</h2>
          <p className="max-w-md text-sm text-ink-muted">Upload a text-based PDF and link it to a part: its pages become searchable,
            and answers and designs can cite them by page.</p>
          <button type="button" onClick={() => openUpload()} className="btn-accent mt-1"><Upload size={15} /> Upload your first datasheet</button>
        </div>
      ) : (
        <>
          <div className="card flex flex-wrap items-center gap-2 p-3">
            <label className="relative min-w-56 flex-1">
              <span className="sr-only">Search datasheets</span>
              <Search size={15} className="pointer-events-none absolute left-2.5 top-2.5 text-ink-muted" />
              <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search by name, part number, manufacturer or component…"
                className="field w-full pl-8" />
            </label>
            <select value={componentId} onChange={(e) => setComponentId(e.target.value)} className="field w-52" aria-label="Component">
              <option value="">All components</option>
              {linked.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
            <input value={manufacturer} onChange={(e) => setManufacturer(e.target.value)} placeholder="Manufacturer"
              className="field w-36" aria-label="Manufacturer" />
            <select value={source} onChange={(e) => setSource(e.target.value)} className="field" aria-label="Source">
              <option value="">Curated + uploaded</option>
              <option value="curated">Curated</option>
              <option value="uploaded">Uploaded</option>
            </select>
            <select value={status} onChange={(e) => setStatus(e.target.value)} className="field" aria-label="Status">
              <option value="">Any status</option>
              <option value="DONE">Indexed</option>
              <option value="EMBEDDING">Processing</option>
              <option value="FAILED">Failed</option>
              <option value="NOT_INDEXED">Not indexed</option>
            </select>
          </div>

          {error && <ErrorBox message={error} onRetry={() => setTick((t) => t + 1)} />}

          <div className="card overflow-hidden">
            <table className="data-table">
              <thead>
                <tr>
                  <th className="px-4 py-2.5">Datasheet</th>
                  <th className="px-3 py-2.5">Manufacturer</th>
                  <th className="px-3 py-2.5">Components</th>
                  <th className="px-3 py-2.5 text-right">Pages</th>
                  <th className="px-3 py-2.5 text-right">Chunks</th>
                  <th className="px-4 py-2.5">Status</th>
                </tr>
              </thead>
              <tbody>
                {rows?.map((r) => (
                  <tr key={r.id} className="cursor-pointer hover:bg-brand-tint" onClick={() => openViewer({ id: r.id })}>
                    <td className="px-4 py-2.5">
                      <button type="button" onClick={(e) => { e.stopPropagation(); openViewer({ id: r.id }); }}
                        className="flex items-start gap-2 text-left">
                        <FileText size={16} className="mt-0.5 shrink-0 text-copper" />
                        <span>
                          <span className="block font-medium text-ink hover:underline">{r.title ?? r.file_name}</span>
                          <span className="block text-xs text-ink-muted">{r.part_number ?? r.file_name}</span>
                        </span>
                      </button>
                    </td>
                    <td className="px-3 py-2.5 text-ink-muted">{r.manufacturer ?? "—"}</td>
                    <td className="px-3 py-2.5">
                      <div className="flex max-w-xs flex-wrap gap-1">
                        {r.component_ids.slice(0, 3).map((c) => <span key={c} className="chip">{names.get(c) ?? c}</span>)}
                        {r.component_ids.length > 3 && <span className="chip">+{r.component_ids.length - 3}</span>}
                      </div>
                    </td>
                    <td className="nums px-3 py-2.5 text-right">{r.page_count ?? "—"}</td>
                    <td className="nums px-3 py-2.5 text-right">{r.chunk_count ?? "—"}</td>
                    <td className="px-4 py-2.5">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <IndexBadge status={r.status} progress={r.progress} error={r.error_message} />
                        {r.review_status === "unreviewed" && (
                          <span className="rounded-full border border-dashed border-copper px-2 py-0.5 text-xs font-medium text-copper-700">Unreviewed</span>
                        )}
                      </div>
                      {r.status === "FAILED" && r.error_message && <p className="mt-1 max-w-xs text-xs text-fail">{r.error_message}</p>}
                    </td>
                  </tr>
                ))}
                {rows?.length === 0 && (
                  <tr><td colSpan={6} className="px-4 py-8 text-center text-sm text-ink-muted">No datasheet matches these filters.</td></tr>
                )}
                {rows === null && !error && (
                  <tr><td colSpan={6} className="px-4 py-8 text-center text-sm text-ink-muted">Loading…</td></tr>
                )}
              </tbody>
            </table>
          </div>
          <p className="nums text-xs text-ink-muted">{total} datasheet{total === 1 ? "" : "s"}</p>
        </>
      )}
    </div>
  );
}
