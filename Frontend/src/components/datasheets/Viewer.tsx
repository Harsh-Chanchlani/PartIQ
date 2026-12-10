/** Datasheet viewer: the browser's PDF viewer on /file (opened at a page), page navigation, download, linked
 *  components and an "Ask this datasheet" panel beside it. */
import { useEffect, useState } from "react";
import { getRegistryEntry, registryFileUrl } from "../../api";
import type { RegistryDatasheet } from "../../types";
import ErrorBox from "../ErrorBox";
import { ChevronLeft, ChevronRight, Download, FileText } from "../Icons";
import { ResizeHandle, usePanelWidth } from "../ResizeHandle";
import { IndexBadge } from "../StatusBadge";
import AskPanel from "./AskPanel";

export default function Viewer({ id, page, onPage, onBack }: {
  id: string; page: number; onPage: (page: number) => void; onBack: () => void;
}) {
  const [entry, setEntry] = useState<RegistryDatasheet | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [goTo, setGoTo] = useState(String(page));
  const panel = usePanelWidth("protopilot.viewer.askWidth", 380, 280);

  useEffect(() => {
    setEntry(null); setError(null);
    getRegistryEntry(id).then(setEntry).catch((e: Error) => setError(e.message));
  }, [id]);
  useEffect(() => setGoTo(String(page)), [page]);

  const last = entry?.page_count ?? undefined;
  const clamp = (n: number) => Math.max(1, last ? Math.min(n, last) : n);
  const jump = () => { const n = parseInt(goTo, 10); if (Number.isFinite(n)) onPage(clamp(n)); };

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex flex-wrap items-center gap-3 border-b border-sand bg-surface px-4 py-2">
        <button type="button" onClick={onBack} className="btn-ghost px-2"><ChevronLeft size={15} /> Library</button>
        <div className="flex min-w-0 flex-1 items-center gap-2">
          <FileText size={18} className="shrink-0 text-copper" />
          <div className="min-w-0">
            <h1 className="truncate text-sm font-semibold" title={entry?.file_name}>{entry?.title ?? entry?.file_name ?? "Loading…"}</h1>
            {entry && <p className="truncate text-xs text-ink-muted">{[entry.manufacturer, entry.part_number].filter(Boolean).join(" · ") || entry.file_name}</p>}
          </div>
          {entry && <IndexBadge status={entry.status} progress={entry.progress} error={entry.error_message} />}
          {entry?.review_status === "unreviewed" && (
            <span className="rounded-full border border-dashed border-copper px-2 py-0.5 text-xs font-medium text-copper-700">Unreviewed</span>
          )}
        </div>
        <nav className="flex items-center gap-1" aria-label="Page navigation">
          <button type="button" className="btn-secondary px-2" onClick={() => onPage(clamp(page - 1))} disabled={page <= 1} aria-label="Previous page"><ChevronLeft size={15} /></button>
          <form onSubmit={(e) => { e.preventDefault(); jump(); }} className="flex items-center gap-1 text-sm text-ink-muted">
            <label htmlFor="goto" className="sr-only">Go to page</label>
            <input id="goto" value={goTo} onChange={(e) => setGoTo(e.target.value.replace(/\D/g, ""))} onBlur={jump}
              className="field nums w-14 py-1 text-center" inputMode="numeric" />
            <span className="nums">/ {last ?? "?"}</span>
          </form>
          <button type="button" className="btn-secondary px-2" onClick={() => onPage(clamp(page + 1))} disabled={last !== undefined && page >= last} aria-label="Next page"><ChevronRight size={15} /></button>
        </nav>
        <a href={registryFileUrl(id)} download={entry?.file_name} className="btn-secondary"><Download size={15} /> Download</a>
      </div>

      {error ? (
        <div className="p-6"><ErrorBox message={error} onRetry={() => getRegistryEntry(id).then(setEntry).catch((e: Error) => setError(e.message))} /></div>
      ) : (
        <div className="flex min-h-0 flex-1">
          <div className="flex min-w-0 flex-1 flex-col bg-sand-soft">
            {/* the hash opens the browser's PDF viewer at the page; the key reloads it when the page changes */}
            <iframe key={`${id}-${page}`} src={registryFileUrl(id, page)} title={entry?.file_name ?? "Datasheet"} className="min-h-0 w-full flex-1 border-0" />
            {entry && entry.components.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 border-t border-sand bg-surface px-4 py-2 text-xs">
                <span className="text-ink-muted">Linked components:</span>
                {entry.components.map((c) => (
                  <span key={c.id} className="chip">{c.name}{c.tier && c.tier !== "A" ? ` · Tier ${c.tier}` : ""}</span>
                ))}
              </div>
            )}
          </div>
          <aside className="relative flex shrink-0 flex-col border-l border-sand bg-surface" style={{ width: panel.width }} aria-label="Ask this datasheet">
            <ResizeHandle {...panel} label="Resize the Ask this datasheet panel" />
            <h2 className="border-b border-sand bg-copper-tint px-4 py-2.5 text-sm font-semibold">Ask this datasheet</h2>
            <div className="min-h-0 flex-1"><AskPanel thisDatasheetId={id} compact /></div>
          </aside>
        </div>
      )}
    </div>
  );
}
