/** Upload a datasheet: drag-and-drop PDF → existing component or new part → live progress until Indexed/Failed. */
import { useEffect, useRef, useState } from "react";
import { ApiError, DATASHEET_MAX_MB, getDatasheetStatus, retryDatasheet, searchComponents, uploadDatasheet } from "../../api";
import { label } from "../../format";
import type { Component, ComponentSummary } from "../../types";
import { Close, FileText, Spinner, Upload } from "../Icons";
import { IndexBadge, StatusBadge } from "../StatusBadge";
import { useDatasheets, type UploadPreset } from "./DatasheetsContext";

const mb = (bytes: number) => `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
const STEP: Record<string, string> = { QUEUED: "Waiting…", EXTRACTING: "Reading pages…", EMBEDDING: "Indexing passages…" };
const RETRYABLE = new Set(["VECTOR_DB_UNAVAILABLE", "EMBEDDER_UNAVAILABLE", "INTERRUPTED", "INTERNAL_ERROR"]);

export function ComponentPicker({ value, onChange }: { value: ComponentSummary | null; onChange: (c: ComponentSummary | null) => void }) {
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
      <div className="flex items-center justify-between rounded-[var(--radius-control)] border border-sand-strong bg-bg px-3 py-1.5 text-sm">
        <span className="text-ink">{value.name} <span className="font-mono text-xs text-ink-muted">{value.id}</span></span>
        <button type="button" onClick={() => onChange(null)} className="btn-ghost px-2 py-0.5 text-xs">Change</button>
      </div>
    );
  }
  return (
    <div className="relative">
      <label className="block">
        <span className="sr-only">Search the catalogue</span>
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search the catalogue, e.g. ESP32, IRLZ44N…" className="field w-full" />
      </label>
      {error && <p className="mt-1 text-xs text-fail">{error}</p>}
      {hits.length > 0 && (
        <ul className="raised absolute z-10 mt-1 max-h-64 w-full overflow-auto rounded-[var(--radius-control)] border border-sand bg-surface py-1 text-sm">
          {hits.map((h) => (
            <li key={h.id}>
              <button type="button" onClick={() => { onChange(h); setQ(""); setHits([]); }}
                className="flex w-full items-center justify-between gap-2 px-3 py-1.5 text-left hover:bg-sand-soft">
                <span className="truncate text-ink">{h.name} <span className="font-mono text-xs text-ink-muted">{h.id}</span></span>
                <span className="shrink-0 text-xs text-ink-muted">{h.label ?? `Tier ${h.tier}`}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {q.trim().length >= 2 && hits.length === 0 && !error && <p className="mt-1 text-xs text-ink-muted">No match. Use "New part" instead.</p>}
    </div>
  );
}

interface Tracking { id: string; name: string; status: string; progress: number; error: string | null; errorCode: string | null; duplicate: boolean }

export default function UploadDialog({ open, preset, catalogue, onClose }: {
  open: boolean; preset?: UploadPreset; catalogue: Component[]; onClose: () => void;
}) {
  const { refreshRegistry, openViewer } = useDatasheets();
  const [file, setFile] = useState<File | null>(null);
  const [drag, setDrag] = useState(false);
  const [target, setTarget] = useState<"existing" | "new">("existing");
  const [component, setComponent] = useState<ComponentSummary | null>(null);
  const [part, setPart] = useState({ name: "", manufacturer: "", part_number: "", category: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tracking, setTracking] = useState<Tracking | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const dialog = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    setError(null); setTracking(null); setFile(null);
    if (preset?.componentId) {
      const c = catalogue.find((x) => x.id === preset.componentId);
      setTarget("existing");
      setComponent(c ? { id: c.id, name: c.name, category: c.category, category_label: c.category_label ?? null, part_number: c.part_number ?? null,
        tier: (c.tier ?? "A") as "A", partial_data: false, origin: "catalogue", label: null } : null);
    }
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    setTimeout(() => dialog.current?.querySelector<HTMLElement>("button, input")?.focus(), 0);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, preset, catalogue, onClose]);

  // live progress until DONE / FAILED
  useEffect(() => {
    if (!tracking || tracking.status === "DONE" || tracking.status === "FAILED") return;
    const timer = setInterval(() => {
      getDatasheetStatus(tracking.id).then((s) => {
        setTracking((t) => t && { ...t, status: s.status, progress: s.progress, error: s.error_message, errorCode: s.error_code });
        if (s.status === "DONE" || s.status === "FAILED") refreshRegistry();
      }).catch(() => undefined);
    }, 1000);
    return () => clearInterval(timer);
  }, [tracking, refreshRegistry]);

  if (!open) return null;

  const categories = [...new Map(catalogue.map((c) => [c.category, c.category_label ?? label(c.category)])).entries()]
    .map(([id, text]) => ({ id, label: text })).sort((a, b) => a.label.localeCompare(b.label));
  const tooBig = file !== null && file.size > DATASHEET_MAX_MB * 1024 * 1024;
  const notPdf = file !== null && !file.name.toLowerCase().endsWith(".pdf");
  const partReady = part.name.trim() && part.manufacturer.trim() && part.part_number.trim() && part.category;
  const ready = file && !tooBig && !notPdf && (target === "existing" ? component : partReady) && !busy;

  async function submit() {
    if (!file || !ready) return;
    setBusy(true); setError(null);
    try {
      const record = await uploadDatasheet(file, target === "existing" ? { componentId: component!.id }
        : { newPart: { name: part.name.trim(), manufacturer: part.manufacturer.trim(), part_number: part.part_number.trim(), category: part.category } });
      setTracking({ id: record.id, name: record.display_name, status: record.status, progress: record.progress,
                    error: record.error_message, errorCode: record.error_code, duplicate: record.duplicate });
      refreshRegistry();
    } catch (e) {
      setError(e instanceof ApiError || e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  async function retry() {
    if (!tracking) return;
    const r = await retryDatasheet(tracking.id);
    setTracking({ ...tracking, status: r.status, progress: r.progress, error: null, errorCode: null });
  }

  return (
    <div className="fixed inset-0 z-40 flex items-start justify-center overflow-y-auto bg-ink/40 p-4 pt-16" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div ref={dialog} role="dialog" aria-modal="true" aria-labelledby="upload-title" className="card raised w-full max-w-lg">
        <header className="flex items-center justify-between rounded-t-[var(--radius-card)] border-b border-sand bg-copper-tint px-5 py-3">
          <h2 id="upload-title" className="flex items-center gap-2 font-semibold"><Upload size={18} className="text-copper-700" /> Upload a datasheet</h2>
          <button type="button" onClick={onClose} className="btn-ghost p-1" aria-label="Close"><Close /></button>
        </header>

        {tracking ? (
          <div className="space-y-4 p-5">
            <p className="flex items-center gap-2 break-all text-sm text-ink"><FileText className="shrink-0 text-ink-muted" /> {tracking.name}</p>
            {tracking.duplicate && (
              <p className="rounded-[var(--radius-control)] border border-sand bg-bg p-2 text-sm text-ink">
                This file was uploaded before, so nothing was re-indexed. Its current state is below.
              </p>
            )}
            <div className="flex items-center gap-2"><IndexBadge status={tracking.status} progress={tracking.progress} error={tracking.error} />
              {STEP[tracking.status] && <span className="text-sm text-ink-muted">{STEP[tracking.status]}</span>}</div>
            {tracking.status !== "DONE" && tracking.status !== "FAILED" && (
              <div className="h-2 overflow-hidden rounded-full bg-sand-soft" role="progressbar" aria-valuenow={tracking.progress} aria-valuemin={0} aria-valuemax={100}>
                <div className="h-full bg-brand transition-all" style={{ width: `${tracking.progress}%` }} />
              </div>
            )}
            {tracking.status === "FAILED" && tracking.error && (
              <p className="rounded-[var(--radius-control)] border border-fail/30 bg-fail-tint p-2 text-sm text-fail">{tracking.error}</p>
            )}
            <div className="flex justify-end gap-2">
              {tracking.status === "FAILED" && tracking.errorCode && RETRYABLE.has(tracking.errorCode) && (
                <button type="button" onClick={() => void retry()} className="btn-secondary">Retry</button>
              )}
              {tracking.status === "DONE" && (
                <button type="button" onClick={() => { onClose(); openViewer({ id: tracking.id }); }} className="btn-primary">Open datasheet</button>
              )}
              <button type="button" onClick={() => { setTracking(null); setFile(null); }} className="btn-secondary">Upload another</button>
              <button type="button" onClick={onClose} className="btn-ghost">Close</button>
            </div>
          </div>
        ) : (
          <form className="space-y-4 p-5" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
            <div
              onDragOver={(e) => { e.preventDefault(); setDrag(true); }} onDragLeave={() => setDrag(false)}
              onDrop={(e) => { e.preventDefault(); setDrag(false); const f = e.dataTransfer.files?.[0]; if (f) { setFile(f); setError(null); } }}
              className={`flex flex-col items-center gap-2 rounded-[var(--radius-card)] border-2 border-dashed p-6 text-center ${drag ? "border-copper bg-copper-tint" : "border-sand-strong bg-bg"}`}>
              <Upload size={26} className="text-copper" />
              <p className="text-sm text-ink">{file ? <span className="font-medium">{file.name}</span> : "Drop a PDF here"}</p>
              {file && <p className={`nums text-xs ${tooBig || notPdf ? "text-fail" : "text-ink-muted"}`}>
                {mb(file.size)}{tooBig ? ` — over the ${DATASHEET_MAX_MB} MB limit` : ""}{notPdf ? " — not a .pdf file" : ""}</p>}
              <button type="button" onClick={() => input.current?.click()} className="btn-secondary">{file ? "Choose another file" : "Browse…"}</button>
              <input ref={input} type="file" accept="application/pdf,.pdf" className="sr-only"
                onChange={(e) => { setFile(e.target.files?.[0] ?? null); setError(null); }} />
            </div>
            <p className="text-xs text-ink-muted">
              Text-based PDF, up to {DATASHEET_MAX_MB} MB (scanned PDFs without a text layer are rejected). It is indexed for search
              and citations only; uploaded parts stay "uploaded, unreviewed" and are never picked for circuits.
            </p>

            <fieldset className="space-y-2">
              <legend className="mb-1 text-sm font-medium text-ink">Link it to</legend>
              <div className="flex rounded-[var(--radius-control)] border border-sand bg-bg p-0.5 text-sm" role="radiogroup">
                {(["existing", "new"] as const).map((t) => (
                  <button key={t} type="button" role="radio" aria-checked={target === t} onClick={() => setTarget(t)}
                    className={`flex-1 rounded-[6px] px-3 py-1 font-medium ${target === t ? "bg-surface text-ink shadow-sm ring-1 ring-sand" : "text-ink-muted hover:text-ink"}`}>
                    {t === "existing" ? "Existing component" : "New part"}
                  </button>
                ))}
              </div>
              {target === "existing" ? <ComponentPicker value={component} onChange={setComponent} /> : (
                <div className="grid grid-cols-2 gap-2">
                  <input className="field" placeholder="Name, e.g. BME280 breakout" aria-label="Part name" value={part.name} maxLength={80}
                    onChange={(e) => setPart({ ...part, name: e.target.value })} />
                  <input className="field" placeholder="Manufacturer" aria-label="Manufacturer" value={part.manufacturer} maxLength={80}
                    onChange={(e) => setPart({ ...part, manufacturer: e.target.value })} />
                  <input className="field" placeholder="Part number" aria-label="Part number" value={part.part_number} maxLength={80}
                    onChange={(e) => setPart({ ...part, part_number: e.target.value })} />
                  <select className="field" aria-label="Category" value={part.category} onChange={(e) => setPart({ ...part, category: e.target.value })}>
                    <option value="">Category…</option>
                    {categories.map((c) => <option key={c.id} value={c.id}>{c.label}</option>)}
                  </select>
                </div>
              )}
            </fieldset>

            {error && <p role="alert"><StatusBadge status="FAIL" label="Upload failed" /> <span className="mt-1 block text-sm text-fail">{error}</span></p>}
            <div className="flex justify-end gap-2">
              <button type="button" onClick={onClose} className="btn-ghost">Cancel</button>
              <button type="submit" disabled={!ready} className="btn-accent">
                {busy ? <><Spinner size={14} /> Uploading…</> : <><Upload size={14} /> Upload</>}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
