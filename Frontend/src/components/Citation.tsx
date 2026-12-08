import { datasheetUrl } from "../api";

export interface CitationLike {
  file: string;
  page: number;
  text_snippet?: string;
  source?: "curated" | "upload";
}

/** Datasheet citation chip (Parts tab, chat replies, "How I decided"): opens the PDF at the cited page. */
export default function CitationChip({ citation }: { citation: CitationLike }) {
  const uploaded = citation.source === "upload";
  return (
    <span className="group relative inline-block align-baseline">
      <a href={datasheetUrl(citation.file, citation.page)} target="_blank" rel="noreferrer"
        className={`cursor-pointer rounded-full border px-2 py-0.5 text-xs no-underline hover:underline focus:outline-none focus:ring-1 focus:ring-slate-400 ${uploaded
          ? "border-amber-300 bg-amber-50 text-amber-800" : "border-slate-300 bg-slate-50 text-slate-600"}`}>
        {uploaded ? "uploaded " : "datasheet "}p.{citation.page}
      </a>
      <span role="tooltip" className="pointer-events-none invisible absolute bottom-full left-0 z-10 mb-1 w-72 rounded-md bg-slate-900 p-2 text-xs text-slate-100 shadow-lg group-hover:visible group-focus-within:visible">
        <span className="block break-all font-medium text-slate-300">{citation.file}, page {citation.page}</span>
        {uploaded && <span className="mt-1 block text-amber-300">Uploaded datasheet, not reviewed</span>}
        {citation.text_snippet && <span className="mt-1 block">{citation.text_snippet}</span>}
      </span>
    </span>
  );
}
