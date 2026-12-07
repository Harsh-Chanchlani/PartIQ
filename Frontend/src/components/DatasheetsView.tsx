import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ApiError, DATASHEET_MAX_MB, askDatasheet, deleteDatasheet, getDatasheet, listDatasheets, retryDatasheet,
  searchComponents, uploadDatasheet,
} from "../api";
import { label } from "../format";
import type { AskResult, Component, ComponentSummary, Datasheet, DatasheetStatus } from "../types";
import ErrorBox from "./ErrorBox";

const ACTIVE: DatasheetStatus[] = ["QUEUED", "EXTRACTING", "EMBEDDING"];
const RETRYABLE = new Set(["VECTOR_DB_UNAVAILABLE", "EMBEDDER_UNAVAILABLE", "INTERRUPTED", "INTERNAL_ERROR"]);
const STATUS_TEXT: Record<DatasheetStatus, string> = {
  QUEUED: "Waiting…", EXTRACTING: "Reading pages…", EMBEDDING: "Indexing…", DONE: "Indexed", FAILED: "Failed",
};
const STATUS_STYLE: Record<DatasheetStatus, string> = {
  QUEUED: "bg-slate-100 text-slate-600", EXTRACTING: "bg-sky-100 text-sky-800", EMBEDDING: "bg-sky-100 text-sky-800",
  DONE: "bg-emerald-100 text-emerald-800", FAILED: "bg-red-100 text-red-800",
};
const mb = (bytes: number) => `${(bytes / (1024 * 1024)).toFixed(1)} MB`;

/** Upload error text: server messages are user-facing; network errors get the API's own message. */
function uploadError(e: unknown): string {
  return e instanceof ApiError || e instanceof Error ? e.message : String(e);
}

function StatusBadge({ d }: { d: Datasheet }) {
  return <span className={`rounded px-1.5 py-0.5 text-[11px] font-medium ${STATUS_STYLE[d.status]}`}>{STATUS_TEXT[d.status]}</span>;
}

function Progress({ d }: { d: Datasheet }) {
  return (
    <div className="space-y-1">
      <div className="flex justify-between text-xs text-slate-600">
        <span>{STATUS_TEXT[d.status]}</span><span>{d.progress}%</span>
      </div>
      <div className="h-2 overflow-hidden rounded bg-slate-200" role="progressbar" aria-valuenow={d.progress} aria-valuemin={0} aria-valuemax={100}>
        <div className="h-full bg-slate-800 transition-all" style={{ width: `${d.progress}%` }} />
      </div>
    </div>
  );
}

// ── upload form ──────────────────────────────────────────────────────────────
function ComponentPicker({ value, onChange }: { value: ComponentSummary | null; onChange: (c: ComponentSummary | null) => void }) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<ComponentSummary[]>([]);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (q.trim().length < 2) { setHits([]); return; }
    const timer = setTimeout(() => {
      searchComponents(q.trim()).then((r) => { setHits(r.slice(0, 8)); setError(null); }).catch((e: Error) => setError(e.message));
    }, 250);
    return () => clearTimeout(timer);
  }, [q]);

  if (value) {
    return (
      <div className="flex items-center justify-between rounded-md border border-slate-300 bg-slate-50 px-3 py-1.5 text-sm">
        <span>{value.name} <span className="font-mono text-xs text-slate-500">{value.id}</span>
          {value.label && <span className="ml-2 rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800">{value.label}</span>}</span>
        <button type="button" onClick={() => onChange(null)} className="text-xs text-slate-500 hover:text-slate-800">Change</button>
      </div>
    );
  }
  return (
    <div className="relative">
      <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search the catalogue, e.g. ESP32, IRLZ44N…"
        className="w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm focus:border-slate-500 focus:outline-none" />
      {error && <p className="mt-1 text-xs text-red-700">{error}</p>}
      {hits.length > 0 && (
        <ul className="absolute z-10 mt-1 max-h-64 w-full overflow-auto rounded-md border border-slate-200 bg-white py-1 text-sm shadow-lg">
          {hits.map((h) => (
            <li key={h.id}>
              <button type="button" onClick={() => { onChange(h); setQ(""); setHits([]); }}
                className="flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left hover:bg-slate-50">
                <span className="truncate">{h.name} <span className="font-mono text-xs text-slate-400">{h.id}</span></span>
                <span className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] ${h.tier === "A" ? "bg-emerald-100 text-emerald-800" : "bg-amber-100 text-amber-800"}`}>
                  {h.label ?? (h.tier === "A" ? "A · verified" : "B · partial data")}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {q.trim().length >= 2 && hits.length === 0 && !error && <p className="mt-1 text-xs text-slate-400">No match. Use "New part" instead.</p>}
    </div>
  );
}

function UploadForm({ categories, onUploaded }: { categories: { id: string; label: string }[]; onUploaded: (d: Datasheet) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [target, setTarget] = useState<"existing" | "new">("existing");
  const [component, setComponent] = useState<ComponentSummary | null>(null);
  const [part, setPart] = useState({ name: "", manufacturer: "", part_number: "", category: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);
  const input = useRef<HTMLInputElement>(null);

  const tooBig = file !== null && file.size > DATASHEET_MAX_MB * 1024 * 1024;
  const notPdf = file !== null && !file.name.toLowerCase().endsWith(".pdf");
  const partReady = part.name.trim() && part.manufacturer.trim() && part.part_number.trim() && part.category;
  const ready = file && !tooBig && !notPdf && (target === "existing" ? component : partReady);

  async function submit() {
    if (!file || !ready) return;
    setBusy(true); setError(null); setInfo(null);
    try {
      const record = await uploadDatasheet(file, target === "existing" ? { componentId: component!.id }
        : { newPart: { name: part.name.trim(), manufacturer: part.manufacturer.trim(), part_number: part.part_number.trim(), category: part.category } });
      if (record.duplicate) setInfo(`This file was already uploaded on ${new Date(record.created_at).toLocaleString()} (${STATUS_TEXT[record.status].toLowerCase()}). Nothing was re-indexed.`);
      onUploaded(record);
      setFile(null);
      if (input.current) input.current.value = "";
    } catch (e) {
      setError(uploadError(e));
    } finally {
      setBusy(false);
    }
  }

  const field = "w-full rounded-md border border-slate-300 px-3 py-1.5 text-sm focus:border-slate-500 focus:outline-none";
  return (
    <section className="space-y-4 rounded-lg border border-slate-200 bg-white p-4">
      <div>
        <h2 className="font-medium">Upload a datasheet</h2>
        <p className="text-xs text-slate-500">
          Text-based PDF, up to {DATASHEET_MAX_MB} MB. It is indexed for search and citations only. Uploaded parts stay
          Tier B ("uploaded — unreviewed") and are never picked for circuits.
        </p>
      </div>
      <div>
        <input ref={input} type="file" accept="application/pdf,.pdf" onChange={(e) => { setFile(e.target.files?.[0] ?? null); setError(null); setInfo(null); }}
          className="block w-full text-sm file:mr-3 file:rounded-md file:border-0 file:bg-slate-800 file:px-3 file:py-1.5 file:text-sm file:text-white" />
        {file && <p className={`mt-1 text-xs ${tooBig || notPdf ? "text-red-700" : "text-slate-500"}`}>
          {file.name} · {mb(file.size)}{tooBig ? ` (over the ${DATASHEET_MAX_MB} MB limit)` : ""}{notPdf ? " (not a .pdf file)" : ""}
        </p>}
      </div>
      <div className="flex gap-1 rounded-md border border-slate-200 p-0.5 text-sm" role="tablist">
        {(["existing", "new"] as const).map((t) => (
          <button key={t} type="button" role="tab" aria-selected={target === t} onClick={() => setTarget(t)}
            className={`flex-1 rounded px-3 py-1 ${target === t ? "bg-slate-800 text-white" : "text-slate-600 hover:bg-slate-100"}`}>
            {t === "existing" ? "Existing component" : "New part"}
          </button>
        ))}
      </div>
      {target === "existing" ? <ComponentPicker value={component} onChange={setComponent} /> : (
        <div className="grid grid-cols-2 gap-2">
          <input className={field} placeholder="Name, e.g. BME280 breakout" value={part.name} maxLength={80}
            onChange={(e) => setPart({ ...part, name: e.target.value })} />
          <input className={field} placeholder="Manufacturer" value={part.manufacturer} maxLength={80}
            onChange={(e) => setPart({ ...part, manufacturer: e.target.value })} />
          <input className={field} placeholder="Part number" value={part.part_number} maxLength={80}
            onChange={(e) => setPart({ ...part, part_number: e.target.value })} />
          <select className={field} value={part.category} onChange={(e) => setPart({ ...part, category: e.target.value })}>
            <option value="">Category…</option>
            {categories.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
          </select>
        </div>
      )}
      {error && <ErrorBox message={error} />}
      {info && <p className="rounded-md border border-sky-200 bg-sky-50 p-2 text-sm text-sky-900">{info}</p>}
      <button type="button" onClick={() => void submit()} disabled={!ready || busy}
        className="rounded-md bg-slate-800 px-4 py-1.5 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-40">
        {busy ? "Uploading…" : "Upload and index"}
      </button>
    </section>
  );
}

// ── ask ──────────────────────────────────────────────────────────────────────
function AskBox({ componentId }: { componentId: string }) {
  const [question, setQuestion] = useState("");
  const [result, setResult] = useState<AskResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { setResult(null); setError(null); }, [componentId]);

  async function ask() {
    if (question.trim().length < 2) return;
    setBusy(true); setError(null);
    try { setResult(await askDatasheet(componentId, question.trim())); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return (
    <section className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
      <h2 className="font-medium">Ask this datasheet <span className="font-mono text-xs font-normal text-slate-500">{componentId}</span></h2>
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); void ask(); }}>
        <input value={question} onChange={(e) => setQuestion(e.target.value)} placeholder="e.g. What is the supply voltage range?"
          className="flex-1 rounded-md border border-slate-300 px-3 py-1.5 text-sm focus:border-slate-500 focus:outline-none" />
        <button type="submit" disabled={busy || question.trim().length < 2}
          className="rounded-md bg-slate-800 px-3 text-sm text-white hover:bg-slate-700 disabled:opacity-40">{busy ? "Asking…" : "Ask"}</button>
      </form>
      {error && <ErrorBox message={error} onRetry={() => void ask()} />}
      {result && (
        <div className="space-y-2 text-sm">
          <p className="whitespace-pre-wrap text-slate-800">{result.answer}</p>
          {result.status !== "answered" && <p className="text-xs text-amber-700">The datasheet text did not fully answer this ({result.status}).</p>}
          {result.sources.length > 0 && (
            <ul className="space-y-1.5">
              {result.sources.map((s) => (
                <li key={s.id} className={`rounded-md border p-2 text-xs ${s.cited ? "border-slate-400" : "border-slate-200 opacity-70"}`}>
                  <div className="mb-1 flex flex-wrap items-center gap-2">
                    <span className="font-mono font-semibold">[{s.id}]</span>
                    <span>{s.file}, page {s.page}{s.section ? ` · ${s.section}` : ""}</span>
                    {s.source === "upload" && <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] text-amber-800">uploaded, unreviewed</span>}
                  </div>
                  <p className="line-clamp-3 text-slate-600">{s.text}</p>
                </li>
              ))}
            </ul>
          )}
          <p className="text-[11px] text-slate-400">Answers quote datasheet text only; they never change catalogue specs.</p>
        </div>
      )}
    </section>
  );
}

// ── view ─────────────────────────────────────────────────────────────────────
export default function DatasheetsView({ catalogue }: { catalogue: Component[] }) {
  const [rows, setRows] = useState<Datasheet[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [rowErrors, setRowErrors] = useState<Record<string, string>>({});
  const [selected, setSelected] = useState<string | null>(null); // datasheet id (for Ask)

  const categories = useMemo(() => {
    const seen = new Map<string, string>();
    catalogue.forEach((c) => { if (!seen.has(c.category)) seen.set(c.category, c.category_label ? `${c.category_label} (${label(c.category)})` : label(c.category)); });
    return [...seen].map(([id, text]) => ({ id, label: text })).sort((a, b) => a.label.localeCompare(b.label));
  }, [catalogue]);

  const load = useCallback(() => {
    listDatasheets().then((r) => { setRows(r); setError(null); }).catch((e: Error) => setError(e.message));
  }, []);
  useEffect(load, [load]);

  // poll every 2 s while anything is being indexed
  const active = rows?.filter((r) => ACTIVE.includes(r.status)) ?? [];
  useEffect(() => {
    if (active.length === 0) return;
    const timer = setInterval(() => {
      Promise.all(active.map((r) => getDatasheet(r.id)))
        .then((fresh) => setRows((old) => old?.map((r) => fresh.find((f) => f.id === r.id) ?? r) ?? null))
        .catch(() => load());
    }, 2000);
    return () => clearInterval(timer);
  }, [active.map((r) => r.id).join(","), load]); // eslint-disable-line react-hooks/exhaustive-deps

  async function act(id: string, action: () => Promise<unknown>) {
    setRowErrors((e) => ({ ...e, [id]: "" }));
    try { await action(); load(); } catch (e) { setRowErrors((x) => ({ ...x, [id]: (e as Error).message })); }
  }

  const chosen = rows?.find((r) => r.id === selected && r.status === "DONE") ?? null;
  const newest = rows?.[0];

  return (
    <div className="grid gap-5 p-5 xl:grid-cols-[minmax(0,380px)_minmax(0,1fr)]">
      <div className="space-y-5">
        <UploadForm categories={categories} onUploaded={(d) => { load(); setSelected(d.id); }} />
        {newest && ACTIVE.includes(newest.status) && (
          <section className="rounded-lg border border-slate-200 bg-white p-4"><p className="mb-2 truncate text-sm font-medium">{newest.display_name}</p><Progress d={newest} /></section>
        )}
        {chosen ? <AskBox componentId={chosen.component_id} /> : (
          <p className="rounded-lg border border-dashed border-slate-300 p-4 text-sm text-slate-500">Select an indexed datasheet in the table to ask it questions.</p>
        )}
      </div>

      <section className="min-w-0 space-y-2">
        <h2 className="font-medium">Uploaded datasheets</h2>
        {error && <ErrorBox message={error} onRetry={load} />}
        {rows && rows.length === 0 && <p className="text-sm text-slate-500">Nothing uploaded yet.</p>}
        {rows && rows.length > 0 && (
          <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
          <table className="w-full text-sm">
            <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
              <tr><th className="px-3 py-2">Component</th><th className="px-3 py-2">File</th><th className="px-3 py-2 text-right">Pages</th>
                <th className="px-3 py-2 text-right">Chunks</th><th className="px-3 py-2">Status</th><th className="px-3 py-2">Date</th><th className="px-3 py-2" /></tr>
            </thead>
            <tbody>
              {rows.map((d) => {
                const busy = d.status === "EXTRACTING" || d.status === "EMBEDDING";
                const note = (d.status === "FAILED" && d.error_message) || rowErrors[d.id];
                return (
                  <Fragment key={d.id}>
                  <tr onClick={() => d.status === "DONE" && setSelected(d.id)}
                    className={`border-t border-slate-100 align-top ${d.status === "DONE" ? "cursor-pointer hover:bg-slate-50" : ""} ${selected === d.id ? "bg-slate-50" : ""}`}>
                    <td className="px-3 py-2 font-mono text-xs">{d.component_id}</td>
                    <td className="max-w-[220px] px-3 py-2">
                      <div className="truncate" title={d.display_name}>{d.display_name}</div>
                      <div className="truncate text-xs text-slate-400" title={d.original_filename}>{d.original_filename} · {mb(d.size_bytes)}</div>
                    </td>
                    <td className="px-3 py-2 text-right">{d.page_count ?? "—"}</td>
                    <td className="px-3 py-2 text-right">{d.chunk_count ?? "—"}</td>
                    <td className="px-3 py-2">
                      {ACTIVE.includes(d.status) ? <div className="w-32"><Progress d={d} /></div> : <StatusBadge d={d} />}
                    </td>
                    <td className="whitespace-nowrap px-3 py-2 text-xs text-slate-500">
                      {new Date(d.created_at).toLocaleString(undefined, { dateStyle: "short", timeStyle: "short" })}
                    </td>
                    <td className="space-x-2 whitespace-nowrap px-3 py-2 text-right" onClick={(e) => e.stopPropagation()}>
                      {d.status === "FAILED" && d.error_code && RETRYABLE.has(d.error_code) && (
                        <button onClick={() => void act(d.id, () => retryDatasheet(d.id))} className="text-xs text-slate-700 underline">Retry</button>
                      )}
                      <button disabled={busy} title={busy ? "Wait until indexing finishes" : undefined}
                        onClick={() => { if (confirm(`Delete ${d.display_name}? Its chunks are removed from search.`)) void act(d.id, () => deleteDatasheet(d.id)); }}
                        className="text-xs text-red-700 underline disabled:no-underline disabled:opacity-40">Delete</button>
                    </td>
                  </tr>
                  {note && (
                    <tr className={selected === d.id ? "bg-slate-50" : ""}>
                      <td colSpan={7} className="px-3 pb-2 text-xs text-red-700">{note}</td>
                    </tr>
                  )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
          </div>
        )}
      </section>
    </div>
  );
}
