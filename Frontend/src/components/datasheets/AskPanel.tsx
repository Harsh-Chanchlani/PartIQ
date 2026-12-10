/** "Ask datasheets": scope (this / selected / all), question, answers with citation chips, per-session history. */
import { Fragment, useEffect, useMemo, useRef, useState } from "react";
import { askDatasheets, pageImageUrl } from "../../api";
import type { AskCitation } from "../../types";
import { Ask, CheckCircle, Close, Search, Spinner, Triangle } from "../Icons";
import { StatusBadge } from "../StatusBadge";
import { useDatasheets, type AskTurn } from "./DatasheetsContext";

const shortName = (file: string) => file.split("__")[0].replace(/_/g, " ");

/** Chip "file p.N": opens the viewer at that page; hovering shows the rendered page. */
export function PageChip({ citation }: { citation: Pick<AskCitation, "datasheet_id" | "file_name" | "page" | "snippet" | "source"> }) {
  const { openViewer, idForFile } = useDatasheets();
  const id = citation.datasheet_id ?? idForFile(citation.file_name);
  const [hover, setHover] = useState(false);
  return (
    <span className="relative inline-block" onMouseEnter={() => setHover(true)} onMouseLeave={() => setHover(false)}>
      <button type="button" onClick={() => openViewer({ id: id ?? undefined, file: citation.file_name, page: citation.page })}
        onFocus={() => setHover(true)} onBlur={() => setHover(false)}
        className={`chip nums hover:bg-copper-tint ${citation.source === "upload" ? "border-dashed border-copper" : ""}`}
        title={`${citation.file_name}, page ${citation.page}`}>
        {shortName(citation.file_name)} p.{citation.page}
      </button>
      {hover && (
        <span role="tooltip" className="raised pointer-events-none absolute bottom-full left-0 z-30 mb-2 w-64 overflow-hidden rounded-[var(--radius-control)] border border-sand bg-surface">
          {id && <img src={pageImageUrl(id, citation.page, 60)} alt={`Page ${citation.page} of ${citation.file_name}`}
            className="block max-h-72 w-full object-contain bg-surface" loading="lazy" />}
          <span className="block border-t border-sand p-2 text-xs text-ink">
            <span className="block truncate font-medium">{citation.file_name} · p.{citation.page}</span>
            {citation.source === "upload" && <span className="block text-copper-700">Uploaded datasheet, not reviewed</span>}
            {citation.snippet && <span className="mt-1 line-clamp-3 block text-ink-muted">{citation.snippet}</span>}
          </span>
        </span>
      )}
    </span>
  );
}

/** Answer text with [S1] markers turned into small page links. */
function AnswerText({ text, citations }: { text: string; citations: AskCitation[] }) {
  const byId = new Map(citations.filter((c) => c.id).map((c) => [c.id!, c]));
  const { openViewer } = useDatasheets();
  return (
    <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink">
      {text.split(/(\[S\d+\])/g).map((part, i) => {
        const m = /^\[(S\d+)\]$/.exec(part);
        const c = m ? byId.get(m[1]) : undefined;
        if (!c) return <Fragment key={i}>{part}</Fragment>;
        return (
          <button key={i} type="button" onClick={() => openViewer({ id: c.datasheet_id ?? undefined, file: c.file_name, page: c.page })}
            className="nums mx-0.5 rounded px-1 text-xs font-medium text-copper-700 underline decoration-dotted hover:bg-copper-tint"
            title={`${c.file_name}, page ${c.page}`}>p.{c.page}</button>
        );
      })}
    </p>
  );
}

function TurnView({ turn }: { turn: AskTurn }) {
  const cited = turn.citations.filter((c) => c.cited);
  const shown = (cited.length ? cited : turn.citations).slice(0, 6);
  return (
    <div className="space-y-2">
      <div className="ml-8 rounded-[var(--radius-card)] bg-brand-tint px-3 py-2 text-sm text-ink">{turn.question}</div>
      <div className="card space-y-2 p-3">
        {turn.llmOffline ? (
          <StatusBadge status="WARN" label="HPC offline — showing passages only" />
        ) : turn.noAnswer ? (
          <StatusBadge status="UNKNOWN" label="No relevant passage found" />
        ) : turn.servedBy ? (
          <span className="inline-flex items-center gap-1 text-xs text-ink-muted"><CheckCircle size={13} className="text-pass" /> Answered by: {turn.servedBy}</span>
        ) : null}
        {turn.llmOffline ? (
          <p className="text-sm text-ink">{turn.answer}</p>
        ) : <AnswerText text={turn.answer} citations={turn.citations} />}
        {turn.llmOffline && turn.citations.length > 0 && (
          <ul className="space-y-1.5">
            {turn.citations.slice(0, 4).map((c, i) => (
              <li key={i} className="rounded-[var(--radius-control)] border border-sand bg-zebra p-2 text-xs text-ink">
                <PageChip citation={c} /> <span className="mt-1 block text-ink-muted">{c.snippet}</span>
              </li>
            ))}
          </ul>
        )}
        {!turn.llmOffline && shown.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5 pt-1">
            <span className="text-xs text-ink-muted">Sources:</span>
            {shown.map((c, i) => <PageChip key={i} citation={c} />)}
          </div>
        )}
      </div>
    </div>
  );
}

export default function AskPanel({ thisDatasheetId, defaultScope = "all", compact = false }: {
  thisDatasheetId?: string;
  defaultScope?: "this" | "selected" | "all";
  compact?: boolean;
}) {
  const { registry, history, addTurn, clearHistory } = useDatasheets();
  const [scope, setScope] = useState<"this" | "selected" | "all">(thisDatasheetId ? "this" : defaultScope);
  const [selected, setSelected] = useState<string[]>([]);
  const [filter, setFilter] = useState("");
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => { if (thisDatasheetId) setScope("this"); }, [thisDatasheetId]);

  const key = scope === "all" ? "all" : scope === "this" ? `ds:${thisDatasheetId}` : `sel:${[...selected].sort().join(",")}`;
  const turns = useMemo(() => history.filter((t) => t.key === key), [history, key]);
  useEffect(() => { end.current?.scrollIntoView({ block: "end" }); }, [turns.length, busy]);

  const indexed = registry.filter((r) => r.status === "DONE");
  const pickable = indexed.filter((r) => !filter || `${r.title} ${r.file_name} ${r.component_ids.join(" ")}`.toLowerCase().includes(filter.toLowerCase()));
  const canAsk = question.trim().length >= 2 && !busy && (scope !== "selected" || selected.length > 0);

  async function ask() {
    if (!canAsk) return;
    const q = question.trim();
    setBusy(true); setError(null);
    try {
      const ids = scope === "this" ? [thisDatasheetId!] : scope === "selected" ? selected : [];
      const result = await askDatasheets({
        question: q, scope: scope === "all" ? "all" : "selected", datasheet_ids: ids,
        history: turns.slice(-4).map((t) => ({ question: t.question, answer: t.answer })),
      });
      const served = result.served_by
        ? (result.served_by.provider === "primary" ? `HPC ${result.served_by.model}` : result.served_by.provider === "mock" ? "mock replies" : `${result.served_by.provider} ${result.served_by.model}`)
        : null;
      addTurn({ key, question: q, answer: result.answer, citations: result.citations, servedBy: served,
                llmOffline: result.llm_offline, noAnswer: result.no_answer, at: Date.now() });
      setQuestion("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const scopes: { id: "this" | "selected" | "all"; label: string }[] = [
    ...(thisDatasheetId ? [{ id: "this" as const, label: "This datasheet" }] : []),
    { id: "selected", label: "Selected datasheets" },
    { id: "all", label: "All datasheets" },
  ];

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="space-y-2 border-b border-sand p-3">
        <div className="flex rounded-[var(--radius-control)] border border-sand bg-bg p-0.5 text-xs" role="radiogroup" aria-label="Search scope">
          {scopes.map((s) => (
            <button key={s.id} type="button" role="radio" aria-checked={scope === s.id} onClick={() => setScope(s.id)}
              className={`flex-1 rounded-[6px] px-2 py-1 font-medium ${scope === s.id ? "bg-surface text-ink shadow-sm ring-1 ring-sand" : "text-ink-muted hover:text-ink"}`}>
              {s.label}
            </button>
          ))}
        </div>
        {scope === "selected" && (
          <div className="space-y-1.5">
            <label className="relative block">
              <span className="sr-only">Filter datasheets</span>
              <Search size={14} className="pointer-events-none absolute left-2 top-2 text-ink-muted" />
              <input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter datasheets…" className="field w-full pl-7 text-xs" />
            </label>
            <ul className={`overflow-auto rounded-[var(--radius-control)] border border-sand bg-surface ${compact ? "max-h-28" : "max-h-40"}`}>
              {pickable.map((r) => (
                <li key={r.id}>
                  <label className="flex cursor-pointer items-center gap-2 px-2 py-1 text-xs text-ink hover:bg-sand-soft">
                    <input type="checkbox" className="accent-brand" checked={selected.includes(r.id)}
                      onChange={(e) => setSelected((cur) => e.target.checked ? [...cur, r.id] : cur.filter((x) => x !== r.id))} />
                    <span className="truncate">{r.title ?? r.file_name}</span>
                  </label>
                </li>
              ))}
              {pickable.length === 0 && <li className="px-2 py-1.5 text-xs text-ink-muted">No indexed datasheet matches.</li>}
            </ul>
            <p className="text-xs text-ink-muted">{selected.length} selected</p>
          </div>
        )}
      </div>

      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-3" aria-live="polite">
        {turns.length === 0 && !busy && (
          <div className="flex flex-col items-center gap-2 py-6 text-center text-sm text-ink-muted">
            <Ask size={28} className="text-copper" />
            <p>Ask about pins, supply ranges, timing or limits. Answers quote the datasheets with page links and never change catalogue specs.</p>
          </div>
        )}
        {turns.map((t) => <TurnView key={t.at} turn={t} />)}
        {busy && <p className="flex items-center gap-2 text-sm text-ink-muted"><Spinner size={14} /> Searching the datasheets…</p>}
        {error && <p className="flex items-center gap-1.5 text-sm text-fail"><Triangle size={14} /> {error}</p>}
        <div ref={end} />
      </div>

      <form className="space-y-2 border-t border-sand p-3" onSubmit={(e) => { e.preventDefault(); void ask(); }}>
        <label className="block">
          <span className="sr-only">Question</span>
          <textarea value={question} onChange={(e) => setQuestion(e.target.value)} rows={compact ? 2 : 3} maxLength={1000}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void ask(); } }}
            placeholder="e.g. What is the supply voltage range?" className="field w-full resize-none" />
        </label>
        <div className="flex items-center justify-between gap-2">
          {turns.length > 0 ? (
            <button type="button" onClick={() => clearHistory(key)} className="btn-ghost px-2 py-1 text-xs text-ink-muted">
              <Close size={12} /> Clear history
            </button>
          ) : <span />}
          <button type="submit" disabled={!canAsk} className="btn-primary">{busy ? "Asking…" : "Ask"}</button>
        </div>
      </form>
    </div>
  );
}
