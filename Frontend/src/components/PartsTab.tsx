import { useState } from "react";
import { exportBomCsv, saveBlob } from "../api";
import { inr, label, specText } from "../format";
import type { Citation, Component, GenerateResponse, SelectedPart } from "../types";
import ErrorBox from "./ErrorBox";

interface Props {
  result: GenerateResponse;
  catalogue: Component[];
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

function CitationChip({ citation }: { citation: Citation }) {
  const uploaded = citation.source === "upload";
  return (
    <span className="group relative inline-block">
      <span tabIndex={0} className={`cursor-help rounded-full border px-2 py-0.5 text-xs focus:outline-none focus:ring-1 focus:ring-slate-400 ${uploaded
        ? "border-amber-300 bg-amber-50 text-amber-800" : "border-slate-300 bg-slate-50 text-slate-600"}`}>
        {uploaded ? "uploaded " : "datasheet "}p.{citation.page}
      </span>
      <span role="tooltip" className="pointer-events-none invisible absolute bottom-full left-0 z-10 mb-1 w-72 rounded-md bg-slate-900 p-2 text-xs text-slate-100 shadow-lg group-hover:visible group-focus-within:visible">
        <span className="mb-1 block font-medium text-slate-300">{citation.file}, page {citation.page}</span>
        {uploaded && <span className="mb-1 block text-amber-300">Uploaded datasheet, not reviewed</span>}
        {citation.text_snippet}
      </span>
    </span>
  );
}

function TierBadge({ tier }: { tier?: Component["tier"] }) {
  if (tier === "B") return <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-800" title="Some specs are missing: shown for reference only">B · partial data</span>;
  if (tier === "C") return <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-medium text-slate-600">C · listed only</span>;
  return <span className="rounded bg-emerald-100 px-1.5 py-0.5 text-[10px] font-medium text-emerald-800" title="Tier A: complete catalogue data">A · verified</span>;
}

/** category > subcategory > family, skipping what the catalogue does not have. */
function categoryPath(c?: Component): string | null {
  if (!c) return null;
  return [c.category_label ?? label(c.category), c.subcategory && label(c.subcategory), c.family_id && label(c.family_id)]
    .filter(Boolean).join(" › ");
}

function PartCard({ part, component, names }: { part: SelectedPart; component?: Component; names: Map<string, string> }) {
  const all = component?.specs ?? {};
  const specs = KEY_SPECS.filter((k) => all[k] && all[k].value !== null).slice(0, MAX_SPECS).map((k) => [k, all[k]] as const);
  return (
    <article className="rounded-lg border border-slate-200 bg-white p-4">
      <header className="mb-1 flex items-baseline justify-between gap-2">
        <h3 className="font-medium">{component?.name ?? part.component_id}</h3>
        <span className="font-mono text-xs text-slate-400">{part.ref}{part.quantity > 1 ? ` ×${part.quantity}` : ""}</span>
      </header>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <span className="text-xs uppercase tracking-wide text-slate-500">{label(part.role)}</span>
        {component && <TierBadge tier={component.tier} />}
      </div>
      {categoryPath(component) && <p className="mb-2 text-xs text-slate-500">{categoryPath(component)}</p>}
      <p className="mb-3 text-sm text-slate-700">{part.reason}</p>
      {specs.length === 0 && <p className="mb-3 text-xs text-slate-400">No key specs in the catalogue yet.</p>}
      {specs.length > 0 && (
        <dl className="mb-3 grid grid-cols-2 gap-x-4 gap-y-1 text-xs">
          {specs.map(([key, spec]) => (
            <div key={key} className="flex justify-between gap-2 border-b border-slate-100 py-0.5">
              <dt className="text-slate-500">{label(key)}</dt>
              <dd className="text-right font-medium" title={spec.verified ? "verified from datasheet" : "not verified"}>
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
        <ul className="mb-2 list-disc pl-4 text-xs text-amber-700">
          {part.warnings.map((w) => <li key={w}>{w}</li>)}
        </ul>
      )}
      {part.alternatives.length > 0 && (
        <p className="text-xs text-slate-500">Alternatives: {part.alternatives.map((a) => names.get(a) ?? a).join(", ")}</p>
      )}
    </article>
  );
}

export default function PartsTab({ result, catalogue }: Props) {
  const [downloading, setDownloading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const byId = new Map(catalogue.map((c) => [c.id, c]));
  const names = new Map(catalogue.map((c) => [c.id, c.name]));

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
        <details className="rounded-md border border-slate-200 bg-white p-3 text-sm" open>
          <summary className="cursor-pointer font-medium">Explanation</summary>
          <p className="mt-2 whitespace-pre-wrap text-slate-700">{result.explanation}</p>
        </details>
      )}
      {result.notes.length > 0 && (
        <ul className="space-y-1 rounded-md border border-slate-200 bg-white p-3 text-sm text-slate-600">
          {result.notes.map((n) => <li key={n}>{n}</li>)}
        </ul>
      )}
      <div className="grid gap-3 xl:grid-cols-2">
        {result.parts.map((p) => <PartCard key={p.ref ?? p.role} part={p} component={byId.get(p.component_id)} names={names} />)}
      </div>
      <p className="text-xs text-slate-400">* value not yet verified against the datasheet</p>

      <section>
        <div className="mb-2 flex items-center justify-between">
          <h2 className="font-medium">Bill of materials</h2>
          <button onClick={download} disabled={downloading}
            className="rounded-md border border-slate-300 bg-white px-3 py-1 text-sm hover:bg-slate-50 disabled:opacity-50">
            {downloading ? "Preparing…" : "Download CSV"}
          </button>
        </div>
        {error && <div className="mb-2"><ErrorBox message={error} onRetry={download} /></div>}
        <table className="w-full overflow-hidden rounded-lg border border-slate-200 bg-white text-sm">
          <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
            <tr>
              <th className="px-3 py-2">Part</th><th className="px-3 py-2 text-right">Qty</th>
              <th className="px-3 py-2 text-right">Unit</th><th className="px-3 py-2 text-right">Total</th>
              <th className="px-3 py-2">Source</th>
            </tr>
          </thead>
          <tbody>
            {result.bom.map((line) => (
              <tr key={line.component_id} className="border-t border-slate-100">
                <td className="px-3 py-1.5">{line.name}</td>
                <td className="px-3 py-1.5 text-right">{line.quantity}</td>
                <td className="px-3 py-1.5 text-right">{inr(line.unit_price_inr)}</td>
                <td className="px-3 py-1.5 text-right">{inr(line.line_total_inr)}</td>
                <td className="px-3 py-1.5 text-xs text-slate-500">{line.price_source ?? "price unknown"}</td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr className="border-t border-slate-200 font-medium">
              <td className="px-3 py-2" colSpan={3}>Total{result.bom_partial ? " (partial: some prices unknown)" : ""}</td>
              <td className="px-3 py-2 text-right">{inr(result.bom_total_inr)}</td>
              <td />
            </tr>
          </tfoot>
        </table>
      </section>
    </div>
  );
}
