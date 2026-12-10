import { useEffect, useRef, useState } from "react";
import { exportBomCsv, saveBlob } from "../api";
import { inr, label, specText } from "../format";
import type { Component, GenerateResponse, SelectedPart } from "../types";
import CitationChip from "./Citation";
import ErrorBox from "./ErrorBox";
import Markdown from "./Markdown";
import { OffCatalogueCard, ProvenanceBadge } from "./Provenance";

interface Props {
  result: GenerateResponse;
  catalogue: Component[];
  selectedRef?: string | null; // a part picked in the Architecture tab: highlighted and scrolled into view
}

const MAX_SPECS = 5;
// Specs a beginner (and the rule checks) care about, in display order. Others stay in the catalogue.
const KEY_SPECS = [
  "logic_voltage", "wifi", "supply_min", "supply_max", "module_supply_min", "module_supply_max",
  "barrel_jack_input_voltage_min", "barrel_jack_input_voltage_max", "gpio_max_current_ma",
  "gpio_source_current_typical_ma", "regulated_rail_label", "output_high_v", "detection_range_max",
  "logic_level", "vgs_th_max", "id_max_a", "vds_max", "if_a", "vrrm_v", "coil_voltage", "coil_current_ma",
  "resistance_nominal", "rated_current_ma", "max_current_a",
];

function TierBadge({ tier }: { tier?: Component["tier"] }) {
  if (tier === "B") return <span className="rounded bg-warn-tint px-1.5 py-0.5 text-[10px] font-medium text-warn" title="Some specs are missing: shown for reference only">B · partial data</span>;
  if (tier === "C") return <span className="rounded bg-sand-soft px-1.5 py-0.5 text-[10px] font-medium text-ink-muted">C · listed only</span>;
  return <span className="rounded bg-pass-tint px-1.5 py-0.5 text-[10px] font-medium text-pass" title="Tier A: complete catalogue data">A · verified</span>;
}

/** category > subcategory > family, skipping what the catalogue does not have. */
function categoryPath(c?: Component): string | null {
  if (!c) return null;
  return [c.category_label ?? label(c.category), c.subcategory && label(c.subcategory), c.family_id && label(c.family_id)]
    .filter(Boolean).join(" › ");
}

function PartCard({ part, component, names, selected = false }: {
  part: SelectedPart; component?: Component; names: Map<string, string>; selected?: boolean;
}) {
  const ref = useRef<HTMLElement>(null);
  useEffect(() => { if (selected) ref.current?.scrollIntoView({ block: "center", behavior: "smooth" }); }, [selected]);
  const all = component?.specs ?? {};
  const specs = KEY_SPECS.filter((k) => all[k] && all[k].value !== null).slice(0, MAX_SPECS).map((k) => [k, all[k]] as const);
  return (
    <article ref={ref} aria-current={selected || undefined}
      className={`rounded-xl border bg-surface p-4 ${selected ? "border-copper ring-2 ring-copper" : "border-sand"}`}>
      <header className="mb-1 flex items-baseline justify-between gap-2">
        <h3 className="min-w-0 break-words font-medium">{component?.name ?? part.component_id}</h3>
        <span className="shrink-0 font-mono text-xs text-ink-muted">{part.ref}{part.quantity > 1 ? ` ×${part.quantity}` : ""}</span>
      </header>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="text-xs uppercase tracking-wide text-ink-muted">{part.function ?? label(part.role)}</span>
        <ProvenanceBadge value={part.provenance} />
        {component && <TierBadge tier={component.tier} />}
      </div>
      {categoryPath(component) && <p className="mb-2 text-xs text-ink-muted">{categoryPath(component)}</p>}
      <p className="mb-3 text-sm text-ink">{part.reason}</p>
      {specs.length === 0 && <p className="mb-3 text-xs text-ink-muted">No key specs in the catalogue yet.</p>}
      {specs.length > 0 && (
        <dl className="mb-3 grid grid-cols-1 gap-x-4 gap-y-1 text-xs 2xl:grid-cols-2">
          {specs.map(([key, spec]) => (
            <div key={key} className="flex items-baseline justify-between gap-3 border-b border-sand py-0.5">
              <dt className="min-w-0 text-ink-muted">{label(key)}</dt>
              <dd className="shrink-0 text-right font-medium tabular-nums" title={spec.verified ? "verified from datasheet" : "not verified"}>
                {specText(spec)}{spec.verified ? "" : " *"}
              </dd>
            </div>
          ))}
        </dl>
      )}
      {part.citations.length > 0 && (
        <div className="mb-2 flex flex-wrap gap-1.5">
          {part.citations.map((c, i) => <CitationChip key={i} citation={c} />)}
        </div>
      )}
      {part.warnings.length > 0 && (
        <ul className="mb-2 list-disc pl-4 text-xs text-warn">
          {part.warnings.map((w) => <li key={w}>{w}</li>)}
        </ul>
      )}
      {part.alternatives.length > 0 && (
        <p className="text-xs text-ink-muted">Alternatives: {part.alternatives.map((a) => names.get(a) ?? a).join(", ")}</p>
      )}
    </article>
  );
}

export default function PartsTab({ result, catalogue, selectedRef = null }: Props) {
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const byId = new Map(catalogue.map((c) => [c.id, c]));
  const names = new Map(catalogue.map((c) => [c.id, c.name]));
  // the design status is shown in the header and the Architecture tab; the rest read better as sentences
  const notes = result.notes.filter((n) => !/^Design status:/.test(n));

  async function download() {
    setDownloading(true);
    setError(null);
    try {
      saveBlob(await exportBomCsv(result.bom, result.bom_total_inr, result.bom_partial), "bom.csv");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setDownloading(false);
    }
  }

  return (
    <div className="space-y-6">
      {result.explanation && (
        <details className="rounded-lg border border-sand bg-surface p-4 text-sm" open>
          <summary className="cursor-pointer font-medium">Explanation</summary>
          <Markdown text={result.explanation} className="mt-2 leading-relaxed text-ink" />
        </details>
      )}
      {notes.length > 0 && (
        <section className="rounded-lg border border-sand bg-surface p-4 text-sm">
          <h2 className="mb-1.5 font-medium">Notes</h2>
          <ul className="list-disc space-y-1 pl-5 text-ink-muted">
            {notes.map((n) => <li key={n} className="break-words">{n}</li>)}
          </ul>
        </section>
      )}
      <div className="grid gap-3 xl:grid-cols-2">
        {result.parts.map((p) => <PartCard key={p.ref ?? p.role} part={p} component={byId.get(p.component_id)} names={names}
          selected={!!selectedRef && p.ref === selectedRef} />)}
        {(result.off_catalogue ?? []).map((item) => <OffCatalogueCard key={item.ref} item={item} />)}
      </div>
      <p className="text-xs text-ink-muted">* value not yet verified against the datasheet</p>

      <section>
        <div className="mb-2 flex items-center justify-between">
          <h2 className="font-medium">Bill of materials</h2>
          <button onClick={download} disabled={downloading}
            className="btn-secondary py-1">
            {downloading ? "Preparing…" : "Download CSV"}
          </button>
        </div>
        {error && <div className="mb-2"><ErrorBox message={error} onRetry={download} /></div>}
        <div className="overflow-x-auto rounded-xl border border-sand bg-surface">
          <table className="data-table min-w-[520px]">
            <thead className="text-xs uppercase tracking-wide">
              <tr>
                <th className="px-3 py-2">Part</th><th className="w-12 px-3 py-2 text-right">Qty</th>
                <th className="w-24 px-3 py-2 text-right">Unit</th><th className="w-24 px-3 py-2 text-right">Total</th>
                <th className="w-28 px-3 py-2">Source</th>
              </tr>
            </thead>
            <tbody>
              {result.bom.map((line) => {
                const off = line.component_id.startsWith("off_catalogue:");
                return (
                  <tr key={line.component_id} className={`align-baseline ${off ? "bg-copper-tint" : ""}`}>
                    <td className="px-3 py-2">{off ? line.name.replace(/\s*\(not in catalogue, price unknown\)$/, "") : line.name}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{line.quantity}</td>
                    <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{inr(line.unit_price_inr)}</td>
                    <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{inr(line.line_total_inr)}</td>
                    <td className="px-3 py-2 text-xs text-ink-muted">
                      {off ? <span className="text-warn">Not in catalogue · price unknown</span> : line.price_source ?? "price unknown"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
            <tfoot>
              <tr className="border-t border-sand align-baseline font-medium">
                <td className="px-3 py-2" colSpan={3}>
                  Total{result.bom_partial && <span className="ml-1 text-xs font-normal text-ink-muted">(partial: some prices unknown)</span>}
                </td>
                <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{inr(result.bom_total_inr)}</td>
                <td />
              </tr>
            </tfoot>
          </table>
        </div>
      </section>
    </div>
  );
}
