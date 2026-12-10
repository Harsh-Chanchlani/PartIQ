import { useEffect, useMemo, useState } from "react";
import ReactFlow, { Background, Controls, Handle, Position, type Edge, type Node, type NodeProps } from "reactflow";
import "reactflow/dist/style.css";
import { getArchitecture } from "../api";
import { label } from "../format";
import type {
  ArchitectureViews, Component, DesignStatus, GenerateResponse, HardwareDesign, OffCatalogueItem, Provenance, SelectedPart,
} from "../types";
import BlockDiagram from "./architecture/BlockDiagram";
import PinMap from "./architecture/PinMap";
import PowerView from "./architecture/PowerView";
import ErrorBox from "./ErrorBox";
import { ProvenanceBadge } from "./Provenance";

type Tone = "block" | "role" | "helper" | "part" | "missing";
interface BoxData {
  title: string;
  subtitle?: string;
  lines?: string[];
  tone: Tone;
}

const TONES: Record<Tone, string> = {
  block: "border-brand/40 bg-brand-tint",
  role: "border-sand-strong bg-surface",
  helper: "border-sand bg-bg text-ink-muted",
  part: "border-pass/40 bg-pass-tint",
  missing: "border-warn/40 bg-warn-tint",
};
const WIDTH = 210;
const COLUMN_X = { block: 0, role: 300, part: 600 };

function Box({ data }: NodeProps<BoxData>) {
  return (
    <div className={`rounded-lg border px-2.5 py-1.5 text-xs shadow-sm ${TONES[data.tone]}`} style={{ width: WIDTH }}>
      <Handle type="target" position={Position.Left} style={{ opacity: 0 }} />
      <div className="font-medium">{data.title}</div>
      {data.subtitle && <div className="truncate text-[11px] text-ink-muted" title={data.subtitle}>{data.subtitle}</div>}
      {data.lines?.map((l) => <div key={l} className="text-[11px] text-warn">{l}</div>)}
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
    if (b.role_id) edges.push({ id: `e:${b.id}`, source: `block:${b.id}`, target: `role:${b.role_id}`, style: { stroke: "var(--color-brand)" } });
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
        type: "smoothstep", style: { stroke: "var(--color-ink-muted)", strokeDasharray: "4 3" } });
    }
    if (r.selected_component_id) {
      add("part", `part:${r.role_id}`, { title: names.get(r.selected_component_id) ?? r.selected_component_id,
        subtitle: r.selected_component_id, tone: helper ? "helper" : "part" });
      edges.push({ id: `p:${r.role_id}`, source: `role:${r.role_id}`, target: `part:${r.role_id}`, style: { stroke: "var(--color-copper)" } });
    }
  }
  return { nodes, edges };
}

const STATUS_STYLE: Record<DesignStatus, string> = {
  COMPLETED: "border-pass/40 bg-pass-tint text-pass",
  GENERATION_READY: "border-pass/40 bg-pass-tint text-pass",
  VALIDATED_WITH_WARNINGS: "border-warn/40 bg-warn-tint text-warn",
  NEEDS_HUMAN_REVIEW: "border-warn/40 bg-warn-tint text-warn",
  NEEDS_CLARIFICATION: "border-warn/40 bg-warn-tint text-warn",
  FAILED: "border-fail/40 bg-fail-tint text-fail",
  DRAFT: "border-sand-strong bg-bg text-ink",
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
    <div className={`space-y-1 rounded-lg border p-3 text-sm ${STATUS_STYLE[design.status]}`}>
      <div>
        <span className="font-semibold">{label(design.status)}</span>
        <span className="ml-2 rounded bg-surface/70 px-1.5 py-0.5 text-xs">{MODE_TEXT[design.mode] ?? design.mode}</span>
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
    <span className="inline-flex items-center gap-1.5 rounded-lg border border-sand bg-surface px-2 py-1 text-xs">
      {refName && <span className="font-mono text-ink-muted">{refName}</span>}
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
    <section className="space-y-3 rounded-xl border border-sand bg-surface p-4 text-sm">
      <div>
        <h2 className="font-medium">What the AI understood</h2>
        <p className="mt-1 text-ink">{plan.plain_language_restatement || plan.goal_summary}</p>
        {plan.behaviour && <p className="mt-1 text-ink-muted"><span className="text-ink-muted">Behaviour:</span> {plan.behaviour}</p>}
        <p className="mt-1 text-xs text-ink-muted">
          {[plan.power && `Power: ${plan.power}`, plan.environment && `Environment: ${plan.environment}`, plan.needs_wifi && "Wi-Fi"]
            .filter(Boolean).join(" · ")}
        </p>
        {plan.safety_note && <p className="mt-2 rounded border border-fail/40 bg-fail-tint p-2 text-xs text-fail">{plan.safety_note}</p>}
      </div>
      <ul className="divide-y divide-sand">
        {rows.map(({ fn, parts, items }) => (
          <li key={fn.name} className="grid gap-2 py-2 md:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)]">
            <div>
              <div className="font-medium">{fn.name}</div>
              {fn.description && <div className="text-xs text-ink-muted">{fn.description}</div>}
            </div>
            <div className="flex flex-wrap items-start gap-1.5">
              {parts.map(chip)}
              {items.map(offChip)}
              {parts.length + items.length === 0 && <span className="text-xs text-warn">No part chosen for this function</span>}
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

/** The original view: functional blocks → roles → selected parts (unchanged). */
function PartsMap({ result, design, names }: { result: GenerateResponse; design: HardwareDesign; names: Map<string, string> }) {
  const graph = useMemo(() => layout(design, names), [design, names]);
  return (
    <div className="space-y-4">
      {result.plan && <PlanView result={result} names={names} />}
      <div className="flex gap-4 text-xs text-ink-muted">
        {([["block", "Functional block"], ["role", "Role"], ["part", "Selected part"], ["missing", "No Tier A part"], ["helper", "Supporting part"]] as const)
          .map(([tone, text]) => (
            <span key={tone} className="flex items-center gap-1.5">
              <span className={`inline-block h-3 w-3 rounded-sm border ${TONES[tone]}`} /> {text}
            </span>
          ))}
      </div>
      <div className="h-[520px] rounded-xl border border-sand bg-surface">
        <ReactFlow nodes={graph.nodes} edges={graph.edges} nodeTypes={nodeTypes} fitView nodesConnectable={false}
          proOptions={{ hideAttribution: true }} minZoom={0.2}>
          <Background gap={16} color="var(--color-sand)" />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>
      {design.mode === "template" && (
        <p className="text-xs text-ink-muted">Template projects use a verified wiring template, so their blocks are not linked to individual roles.</p>
      )}
      {design.assumptions.length > 0 && (
        <ul className="list-disc pl-5 text-xs text-ink-muted">{design.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
      )}
    </div>
  );
}

type View = "map" | "block" | "power" | "pins";
const VIEWS: { id: View; label: string }[] = [
  { id: "map", label: "Parts map" }, { id: "block", label: "Block diagram" }, { id: "power", label: "Power" },
  { id: "pins", label: "Pin map" },
];
const VIEW_KEY = "protopilot.architecture.view";
const readView = (): View => {
  try {
    const v = window.sessionStorage.getItem(VIEW_KEY);
    return VIEWS.some((x) => x.id === v) ? (v as View) : "map";
  } catch { return "map"; }
};

interface Props {
  result: GenerateResponse;
  catalogue: Component[];
  projectId?: string | null;
  versionId?: string | null;
  selectedRef?: string | null;
  onSelectRef?: (ref: string | null) => void;
  onShowTab?: (tab: "parts" | "wiring") => void;
}

export default function ArchitectureTab({ result, catalogue, projectId, versionId, selectedRef = null, onSelectRef, onShowTab }: Props) {
  const names = useMemo(() => new Map(catalogue.map((c) => [c.id, c.name])), [catalogue]);
  const [view, setView] = useState<View>(readView);
  const [views, setViews] = useState<ArchitectureViews | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const design = result.design;

  useEffect(() => {
    setViews(null);
    setError(null);
    if (!projectId || !versionId) return;
    let alive = true;
    getArchitecture(projectId, versionId)
      .then((v) => { if (alive) setViews(v); })
      .catch((e: Error) => { if (alive) setError(e.message); });
    return () => { alive = false; };
  }, [projectId, versionId, tick]);

  const choose = (v: View) => {
    setView(v);
    try { window.sessionStorage.setItem(VIEW_KEY, v); } catch { /* storage blocked: still works for this page */ }
  };
  const select = (ref: string) => onSelectRef?.(ref === selectedRef ? null : ref);
  if (!design) return <p className="text-sm text-ink-muted">This result has no design data.</p>;
  const part = selectedRef ? result.parts.find((p) => p.ref === selectedRef) : undefined;

  return (
    <div className="space-y-4">
      <DesignBanner design={design} />
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div role="tablist" aria-label="Architecture views" className="inline-flex rounded-[var(--radius-control)] border border-sand-strong bg-surface p-0.5">
          {VIEWS.map((v) => (
            <button key={v.id} type="button" role="tab" aria-selected={view === v.id} onClick={() => choose(v.id)}
              className={`rounded-[calc(var(--radius-control)-2px)] px-3 py-1.5 text-sm ${view === v.id ? "bg-ink text-white" : "text-ink hover:bg-sand-soft"}`}>
              {v.label}
            </button>
          ))}
        </div>
        {selectedRef && (
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span>Selected <span className="font-mono font-medium">{selectedRef}</span>{part ? ` · ${names.get(part.component_id) ?? part.component_id}` : ""}</span>
            {onShowTab && <button type="button" className="btn-secondary px-2 py-1 text-xs" onClick={() => onShowTab("parts")}>Show in Parts</button>}
            {onShowTab && <button type="button" className="btn-secondary px-2 py-1 text-xs" onClick={() => onShowTab("wiring")}>Show in Wiring</button>}
            <button type="button" className="btn-ghost px-2 py-1 text-xs" onClick={() => onSelectRef?.(null)}>Clear</button>
          </div>
        )}
      </div>

      {view === "map" ? <PartsMap result={result} design={design} names={names} />
        : !projectId || !versionId ? (
          <p className="text-sm text-ink-muted">Save this result as a project (describe it in the chat) to see the block diagram, power and pin views.</p>
        ) : error ? <ErrorBox message={error} onRetry={() => setTick((t) => t + 1)} />
        : !views ? <p className="text-sm text-ink-muted">Loading the architecture views…</p>
        : view === "block" ? <BlockDiagram key={versionId} diagram={views.block_diagram} selected={selectedRef} onSelect={select} />
        : view === "power" ? <PowerView power={views.power_tree} selected={selectedRef} onSelect={select} />
        : <PinMap view={views.pin_view} />}
    </div>
  );
}
