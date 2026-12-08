import type { OffCatalogueItem, Provenance } from "../types";

const STYLE: Record<Provenance, { text: string; className: string; title: string }> = {
  VERIFIED: {
    text: "Verified", className: "bg-emerald-100 text-emerald-800",
    title: "From a verified template or wiring recipe with complete catalogue data",
  },
  AI_PROPOSED: {
    text: "AI-proposed", className: "bg-blue-100 text-blue-800",
    title: "Chosen by the AI from the catalogue; pins validated and rule checks run",
  },
  AI_SUGGESTED: {
    text: "AI-suggested — verify", className: "bg-amber-100 text-amber-900",
    title: "Not in the catalogue, partial data or not validated: check it before building or buying",
  },
};

/** Trust label for a part or a wire (nothing is shown for results made before the design agent). */
export function ProvenanceBadge({ value }: { value?: Provenance | null }) {
  if (!value) return null;
  const s = STYLE[value];
  return <span className={`whitespace-nowrap rounded px-1.5 py-0.5 text-[10px] font-medium ${s.className}`} title={s.title}>{s.text}</span>;
}

/** Card for a part the catalogue does not have: buy keywords and cautions, never specs or a price. */
export function OffCatalogueCard({ item }: { item: OffCatalogueItem }) {
  return (
    <article className="rounded-lg border border-dashed border-amber-300 bg-amber-50/40 p-4">
      <header className="mb-1 flex items-baseline justify-between gap-2">
        <h3 className="font-medium">{item.generic_name}</h3>
        <span className="font-mono text-xs text-slate-400">{item.ref}{item.quantity > 1 ? ` ×${item.quantity}` : ""}</span>
      </header>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="text-xs uppercase tracking-wide text-slate-500">{item.function}</span>
        <span className="rounded bg-slate-200 px-1.5 py-0.5 text-[10px] font-medium text-slate-700">Not in catalogue</span>
        <ProvenanceBadge value={item.provenance} />
      </div>
      {item.why_needed && <p className="mb-2 text-sm text-slate-700">{item.why_needed}</p>}
      {item.typical_interface && <p className="mb-2 text-xs text-slate-500">Typical interface: {item.typical_interface}</p>}
      {item.buy_search_keywords.length > 0 && (
        <div className="mb-2 flex flex-wrap items-center gap-1.5 text-xs">
          <span className="text-slate-500">Search to buy:</span>
          {item.buy_search_keywords.map((k) => (
            <span key={k} className="rounded-full border border-slate-300 bg-white px-2 py-0.5 text-slate-700">{k}</span>
          ))}
        </div>
      )}
      {item.cautions.length > 0 && (
        <ul className="list-disc pl-4 text-xs text-amber-800">{item.cautions.map((c) => <li key={c}>{c}</li>)}</ul>
      )}
      <p className="mt-2 text-[11px] text-slate-500">No catalogue data or price: check the seller's datasheet before buying.</p>
    </article>
  );
}
