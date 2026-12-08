import { useMemo } from "react";
import ReactFlow, { Background, Controls, Handle, Position, type Edge, type Node, type NodeProps } from "reactflow";
import "reactflow/dist/style.css";
import { label } from "../format";
import type { Component, DesignStatus, GenerateResponse, HardwareDesign, OffCatalogueItem, Provenance, SelectedPart } from "../types";
import { ProvenanceBadge } from "./Provenance";

type Tone = "block" | "role" | "helper" | "part" | "missing";
interface BoxData {
  title: string;
  subtitle?: string;
  lines?: string[];
  tone: Tone;
}

const TONES: Record<Tone, string> = {
  block: "border-sky-300 bg-sky-50",
  role: "border-slate-300 bg-white",
  helper: "border-slate-200 bg-slate-50 text-slate-500",
  part: "border-emerald-300 bg-emerald-50",
  missing: "border-amber-400 bg-amber-50",
};
const WIDTH = 210;
const COLUMN_X = { block: 0, role: 300, part: 600 };

function Box({ data }: NodeProps<BoxData>) {
  return (
    <div className={`rounded-md border px-2.5 py-1.5 text-xs shadow-sm ${TONES[data.tone]}`} style={{ width: WIDTH }}>
      <Handle type="target" position={Position.Left} style={{ opacity: 0 }} />
      <div className="font-medium">{data.title}</div>
      {data.subtitle && <div className="truncate text-[11px] text-slate-500" title={data.subtitle}>{data.subtitle}</div>}
      {data.lines?.map((l) => <div key={l} className="text-[11px] text-amber-800">{l}</div>)}
      <Handle type="source" position={Position.Right} style={{ opacity: 0 }} />
    </div>
  );
}
const nodeTypes = { box: Box };

const height = (d: BoxData) => 44 + (d.lines?.length ?? 0) * 15;

function layout(design: HardwareDesign, names: Map<string, string>): { nodes: Node<BoxData>[]; edges: Edge[] } {
  const nodes: Node<BoxData>[] = [];
  const edges: Edge[] = [];
  const y = { block: 0, role: 0, part: 0 };
  const add = (column: keyof typeof y, id: string, data: BoxData) => {
    nodes.push({ id, type: "box", position: { x: COLUMN_X[column], y: y[column] }, data, draggable: true });
    y[column] += height(data) + 18;
  };
  const linked = new Set(design.blocks.map((b) => b.role_id).filter(Boolean));
  const main = design.roles.filter((r) => r.role_id === design.controller_role || linked.has(r.role_id));
  const helpers = design.roles.filter((r) => !main.includes(r));

  design.blocks.forEach((b) => {
    add("block", `block:${b.id}`, { title: b.label, subtitle: b.capability, tone: "block" });
    if (b.role_id) edges.push({ id: `e:${b.id}`, source: `block:${b.id}`, target: `role:${b.role_id}`, style: { stroke: "#7dd3fc" } });
  });
  for (const r of [...main, ...helpers]) {
    const missing = r.selection_status !== "SELECTED";
    const helper = design.mode === "dynamic" && helpers.includes(r) && !missing; // template roles are all first-class
    add("role", `role:${r.role_id}`, {
      title: `${r.ref ? r.ref + " · " : ""}${label(r.role_id)}`,
      subtitle: [r.interface && label(r.interface), r.category && label(r.category)].filter(Boolean).join(" · ") || undefined,
      tone: missing ? "missing" : helper ? "helper" : "role",
      lines: missing && design.mode === "agent" ? ["Not in catalogue: see Parts"] : missing ? ["No Tier A part", ...(r.suggestions.length ? [`Tier B (partial data): ${r.suggestions.join(", ")}`] : [])] : undefined,
    });
    const parent = main.find((m) => m.role_id !== design.controller_role && r.role_id.startsWith(`${m.role_id}_`));
    if (helpers.includes(r) && parent) {
      edges.push({ id: `h:${r.role_id}`, source: `role:${parent.role_id}`, target: `role:${r.role_id}`,
        type: "smoothstep", style: { stroke: "#cbd5e1", strokeDasharray: "4 3" } });
    }
    if (r.selected_component_id) {
      add("part", `part:${r.role_id}`, { title: names.get(r.selected_component_id) ?? r.selected_component_id,
        subtitle: r.selected_component_id, tone: helper ? "helper" : "part" });
      edges.push({ id: `p:${r.role_id}`, source: `role:${r.role_id}`, target: `part:${r.role_id}`, style: { stroke: "#86efac" } });
    }
  }
  return { nodes, edges };
}

const STATUS_STYLE: Record<DesignStatus, string> = {
  COMPLETED: "border-emerald-300 bg-emerald-50 text-emerald-900",
  GENERATION_READY: "border-emerald-300 bg-emerald-50 text-emerald-900",
  VALIDATED_WITH_WARNINGS: "border-sky-300 bg-sky-50 text-sky-900",
  NEEDS_HUMAN_REVIEW: "border-amber-300 bg-amber-50 text-amber-900",
  NEEDS_CLARIFICATION: "border-amber-300 bg-amber-50 text-amber-900",
  FAILED: "border-red-300 bg-red-50 text-red-900",
  DRAFT: "border-slate-300 bg-slate-50 text-slate-700",
};
const STATUS_TEXT: Record<DesignStatus, string> = {
  COMPLETED: "All checks pass and firmware was generated.",
  GENERATION_READY: "All checks pass. Firmware is not generated for dynamic designs.",
  VALIDATED_WITH_WARNINGS: "No rule failed, but some checks warn or could not be confirmed (missing catalogue data).",
  NEEDS_HUMAN_REVIEW: "Some parts or wires could not be built from catalogue data. A person must check them before building.",
  NEEDS_CLARIFICATION: "Open questions must be answered first.",
  FAILED: "A rule check failed: the design must change before it is built.",
  DRAFT: "Not generated yet.",
};

const AGENT_STATUS_TEXT: Partial<Record<DesignStatus, string>> = {
  COMPLETED: "Every part comes from the catalogue, every wire was validated and no rule check fails. Firmware is not generated for AI-designed projects yet.",
  NEEDS_HUMAN_REVIEW: "Saved, but some parts or wires are AI-suggested, unresolved or fail a check. A person must check them before building.",
};
const MODE_TEXT = { template: "Template", dynamic: "Dynamic", agent: "AI agent" } as const;

export function DesignBanner({ design }: { design: HardwareDesign }) {
  const unresolved = design.connections.filter((c) => c.unresolved).length;
  const text = (design.mode === "agent" && AGENT_STATUS_TEXT[design.status]) || STATUS_TEXT[design.status];
  return (
    <div className={`space-y-1 rounded-md border p-3 text-sm ${STATUS_STYLE[design.status]}`}>
      <div>
        <span className="font-semibold">{label(design.status)}</span>
        <span className="ml-2 rounded bg-white/70 px-1.5 py-0.5 text-xs">{MODE_TEXT[design.mode] ?? design.mode}</span>
        <span className="ml-2">{text}</span>
      </div>
      {unresolved > 0 && <div>{unresolved} wire(s) unresolved: see the Wiring tab.</div>}
      {design.unsupported_requirements.length > 0 && (
        <div><span className="font-medium">Not supported (left out):</span> {design.unsupported_requirements.join("; ")}</div>
      )}
    </div>
  );
}

const same = (a?: string | null, b?: string | null) => !!a && !!b && a.trim().toLowerCase() === b.trim().toLowerCase();

function PartChip({ refName, name, provenance }: { refName: string | null; name: string; provenance?: Provenance | null }) {
  return (
    <span className="inline-flex items-center gap-1.5 rounded-md border border-slate-200 bg-white px-2 py-1 text-xs">
      {refName && <span className="font-mono text-slate-400">{refName}</span>}
      <span>{name}</span>
      <ProvenanceBadge value={provenance} />
    </span>
  );
}

/** Design agent: what the user asked for (plan functions) → the parts chosen for each, with trust labels. */
function PlanView({ result, names }: { result: GenerateResponse; names: Map<string, string> }) {
  const plan = result.plan!;
  const off = result.off_catalogue ?? [];
  const matched = new Set<SelectedPart | OffCatalogueItem>();
  const rows = plan.functions.map((fn) => {
    const parts = result.parts.filter((p) => same(p.function, fn.name));
    const items = off.filter((o) => same(o.function, fn.name));
    [...parts, ...items].forEach((x) => matched.add(x));
    return { fn, parts, items };
  });
  const supporting = result.parts.filter((p) => !matched.has(p));
  const strayOff = off.filter((o) => !matched.has(o));
  const chip = (p: SelectedPart) => (
    <PartChip key={p.ref ?? p.role} refName={p.ref} name={names.get(p.component_id) ?? p.component_id} provenance={p.provenance} />
  );
  const offChip = (o: OffCatalogueItem) => <PartChip key={o.ref} refName={o.ref} name={`${o.generic_name} (not in catalogue)`} provenance={o.provenance} />;
  return (
    <section className="space-y-3 rounded-lg border border-slate-200 bg-white p-4 text-sm">
      <div>
        <h2 className="font-medium">What the AI understood</h2>
        <p className="mt-1 text-slate-700">{plan.plain_language_restatement || plan.goal_summary}</p>
        {plan.behaviour && <p className="mt-1 text-slate-600"><span className="text-slate-500">Behaviour:</span> {plan.behaviour}</p>}
        <p className="mt-1 text-xs text-slate-500">
          {[plan.power && `Power: ${plan.power}`, plan.environment && `Environment: ${plan.environment}`, plan.needs_wifi && "Wi-Fi"]
            .filter(Boolean).join(" · ")}
        </p>
        {plan.safety_note && <p className="mt-2 rounded border border-red-200 bg-red-50 p-2 text-xs text-red-800">{plan.safety_note}</p>}
      </div>
      <ul className="divide-y divide-slate-100">
        {rows.map(({ fn, parts, items }) => (
          <li key={fn.name} className="grid gap-2 py-2 md:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
            <div>
              <div className="font-medium">{fn.name}</div>
              {fn.description && <div className="text-xs text-slate-500">{fn.description}</div>}
            </div>
            <div className="flex flex-wrap items-start gap-1.5">
              {parts.map(chip)}
              {items.map(offChip)}
              {parts.length + items.length === 0 && <span className="text-xs text-amber-700">No part chosen for this function</span>}
            </div>
          </li>
        ))}
        {supporting.length + strayOff.length > 0 && (
          <li className="grid gap-2 py-2 md:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
            <div><div className="font-medium">Controller, power and supporting parts</div></div>
            <div className="flex flex-wrap items-start gap-1.5">{supporting.map(chip)}{strayOff.map(offChip)}</div>
          </li>
        )}
      </ul>
    </section>
  );
}

export default function ArchitectureTab({ result, catalogue }: { result: GenerateResponse; catalogue: Component[] }) {
  const names = useMemo(() => new Map(catalogue.map((c) => [c.id, c.name])), [catalogue]);
  const design = result.design;
  const graph = useMemo(() => (design ? layout(design, names) : null), [design, names]);
  if (!design || !graph) return <p className="text-sm text-slate-500">This result has no design data.</p>;

  return (
    <div className="space-y-4">
      <DesignBanner design={design} />
      {result.plan && <PlanView result={result} names={names} />}
      <div className="flex gap-4 text-xs text-slate-500">
        {([["block", "Functional block"], ["role", "Role"], ["part", "Selected part"], ["missing", "No Tier A part"], ["helper", "Supporting part"]] as const)
          .map(([tone, text]) => (
            <span key={tone} className="flex items-center gap-1.5">
              <span className={`inline-block h-3 w-3 rounded-sm border ${TONES[tone]}`} /> {text}
            </span>
          ))}
      </div>
      <div className="h-[520px] rounded-lg border border-slate-200 bg-white">
        <ReactFlow nodes={graph.nodes} edges={graph.edges} nodeTypes={nodeTypes} fitView nodesConnectable={false}
          proOptions={{ hideAttribution: true }} minZoom={0.2}>
          <Background gap={16} color="#e2e8f0" />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>
      {design.mode === "template" && (
        <p className="text-xs text-slate-500">Template projects use a verified wiring template, so their blocks are not linked to individual roles.</p>
      )}
      {design.assumptions.length > 0 && (
        <ul className="list-disc pl-5 text-xs text-slate-500">{design.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
      )}
    </div>
  );
}
