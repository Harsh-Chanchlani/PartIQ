import { useMemo } from "react";
import ReactFlow, { Background, Controls, Handle, Position, type Edge, type Node, type NodeProps } from "reactflow";
import "reactflow/dist/style.css";
import { label } from "../format";
import type { Component, DesignStatus, GenerateResponse, HardwareDesign } from "../types";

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
      lines: missing ? ["No Tier A part", ...(r.suggestions.length ? [`Tier B (partial data): ${r.suggestions.join(", ")}`] : [])] : undefined,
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

export function DesignBanner({ design }: { design: HardwareDesign }) {
  const unresolved = design.connections.filter((c) => c.unresolved).length;
  return (
    <div className={`space-y-1 rounded-md border p-3 text-sm ${STATUS_STYLE[design.status]}`}>
      <div>
        <span className="font-semibold">{label(design.status)}</span>
        <span className="ml-2 rounded bg-white/70 px-1.5 py-0.5 text-xs">{design.mode === "dynamic" ? "Dynamic" : "Template"}</span>
        <span className="ml-2">{STATUS_TEXT[design.status]}</span>
      </div>
      {unresolved > 0 && <div>{unresolved} wire(s) unresolved: see the Wiring tab.</div>}
      {design.unsupported_requirements.length > 0 && (
        <div><span className="font-medium">Not supported (left out):</span> {design.unsupported_requirements.join("; ")}</div>
      )}
    </div>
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
