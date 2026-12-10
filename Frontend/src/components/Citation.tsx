import { useState } from "react";
import { datasheetUrl, pageImageUrl } from "../api";
import { useDatasheetsOptional } from "./datasheets/DatasheetsContext";

export interface CitationLike {
  file: string;
  page: number;
  text_snippet?: string;
  source?: "curated" | "upload";
}

/** Datasheet citation chip (Parts tab, chat replies, "How I decided"): opens the datasheet viewer at the cited
 *  page; hovering shows the rendered page and the cited text. Outside the app shell it opens the PDF instead. */
export default function CitationChip({ citation }: { citation: CitationLike }) {
  const ctx = useDatasheetsOptional();
  const [hover, setHover] = useState(false);
  const uploaded = citation.source === "upload";
  const id = ctx?.idForFile(citation.file);
  const chip = `chip nums cursor-pointer hover:bg-copper-tint ${uploaded ? "border-dashed border-copper text-copper-700" : ""}`;
  const label = <>{uploaded ? "uploaded " : "datasheet "}p.{citation.page}</>;

  return (
    <span className="relative inline-block align-baseline" onMouseEnter={() => setHover(true)} onMouseLeave={() => setHover(false)}>
      {ctx ? (
        <button type="button" className={chip} onClick={() => ctx.openViewer({ id, file: citation.file, page: citation.page })}
          onFocus={() => setHover(true)} onBlur={() => setHover(false)}>{label}</button>
      ) : (
        <a href={datasheetUrl(citation.file, citation.page)} target="_blank" rel="noreferrer" className={chip}>{label}</a>
      )}
      {hover && (
        <span role="tooltip" className="raised pointer-events-none absolute bottom-full left-0 z-30 mb-1 w-72 overflow-hidden rounded-[var(--radius-control)] border border-sand bg-surface text-xs">
          {id && <img src={pageImageUrl(id, citation.page, 60)} alt="" className="block max-h-64 w-full bg-surface object-contain" loading="lazy" />}
          <span className="block border-t border-sand p-2 text-ink">
            <span className="block break-all font-medium">{citation.file}, page {citation.page}</span>
            {uploaded && <span className="mt-1 block text-copper-700">Uploaded datasheet, not reviewed</span>}
            {citation.text_snippet && <span className="mt-1 line-clamp-4 block text-ink-muted">{citation.text_snippet}</span>}
          </span>
        </span>
      )}
    </span>
  );
}
