import type { OffCatalogueItem, Provenance } from "../types";
import { CheckCircle, Sparkle } from "./Icons";

const STYLE: Record<Provenance, { text: string; className: string; title: string; icon: "check" | "sparkle" | null }> = {
  VERIFIED: {
    text: "Verified", className: "border border-pass/30 bg-pass-tint text-pass", icon: "check",
    title: "From a verified template or wiring recipe with complete catalogue data",
  },
  AI_PROPOSED: {
    text: "AI-proposed", className: "border border-proposed/30 bg-proposed-tint text-proposed", icon: "sparkle",
    title: "Chosen by the AI from the catalogue; pins validated and rule checks run",
  },
  AI_SUGGESTED: {
    text: "AI-suggested — verify", className: "border border-dashed border-copper bg-transparent text-copper-700", icon: null,
    title: "Not in the catalogue, partial data or not validated: check it before building or buying",
  },
};

/** Trust label for a part or a wire (nothing is shown for results made before the design agent). */
export function ProvenanceBadge({ value }: { value?: Provenance | null }) {
  if (!value) return null;
  const s = STYLE[value];
  return (
    <span className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full px-1.5 py-0.5 text-[11px] font-medium ${s.className}`} title={s.title}>
      {s.icon === "check" && <CheckCircle size={12} />}
      {s.icon === "sparkle" && <Sparkle size={12} />}
      {s.text}
    </span>
  );
}

/** Card for a part the catalogue does not have: buy keywords and cautions, never specs or a price. */
export function OffCatalogueCard({ item }: { item: OffCatalogueItem }) {
  return (
    <article className="rounded-xl border border-dashed border-warn/40 bg-warn-tint p-4">
      <header className="mb-1 flex items-baseline justify-between gap-2">
        <h3 className="font-medium">{item.generic_name}</h3>
        <span className="font-mono text-xs text-ink-muted">{item.ref}{item.quantity > 1 ? ` ×${item.quantity}` : ""}</span>
      </header>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="text-xs uppercase tracking-wide text-ink-muted">{item.function}</span>
        <span className="rounded bg-sand-soft px-1.5 py-0.5 text-[10px] font-medium text-ink">Not in catalogue</span>
        <ProvenanceBadge value={item.provenance} />
      </div>
      {item.why_needed && <p className="mb-2 text-sm text-ink">{item.why_needed}</p>}
      {item.typical_interface && <p className="mb-2 text-xs text-ink-muted">Typical interface: {item.typical_interface}</p>}
      {item.buy_search_keywords.length > 0 && (
        <div className="mb-2 flex flex-wrap items-center gap-1.5 text-xs">
          <span className="text-ink-muted">Search to buy:</span>
          {item.buy_search_keywords.map((k) => (
            <span key={k} className="rounded-full border border-sand-strong bg-surface px-2 py-0.5 text-ink">{k}</span>
          ))}
        </div>
      )}
      {item.cautions.length > 0 && (
        <ul className="list-disc pl-4 text-xs text-warn">{item.cautions.map((c) => <li key={c}>{c}</li>)}</ul>
      )}
      <p className="mt-2 text-[11px] text-ink-muted">No catalogue data or price: check the seller's datasheet before buying.</p>
    </article>
  );
}
