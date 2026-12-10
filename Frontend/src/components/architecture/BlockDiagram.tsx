/** Block diagram: inputs → controller → drivers → outputs, power on top. Layout and labels come from the backend. */
import { useCallback, useMemo, useState } from "react";
import ReactFlow, {
  Background, ConnectionMode, Handle, MarkerType, Position, ReactFlowProvider, useNodesState, useReactFlow,
  type Edge, type Node, type NodeProps,
} from "reactflow";
import "reactflow/dist/style.css";
import type { BlockDiagram as Diagram, BlockEdge, BlockNode, SignalKind } from "../../types";
import { Sparkle } from "../Icons";
import { DOMAIN_BORDER, LineSample, RuleBadges, SIGNAL_STYLE } from "./shared";

const WIDTH = 230;
const COLUMN_TEXT: Record<string, string> = {
  power: "Power", input: "Input", controller: "Controller", driver: "Driver", output: "Output",
  off_catalogue: "Not in catalogue",
};

interface NodeData { node: BlockNode; selected: boolean; hovered: boolean }

function Block({ data }: NodeProps<NodeData>) {
  const n = data.node;
  const border = DOMAIN_BORDER[n.domain.key];
  const ring = data.selected ? "ring-2 ring-copper ring-offset-2" : data.hovered ? "ring-1 ring-copper" : "";
  return (
    <div className={`rounded-lg bg-surface px-2.5 py-2 text-xs shadow-sm ${ring}`}
      style={{ width: WIDTH, border: `2px ${n.ai_suggested ? "dashed" : "solid"} ${border}` }}>
      <Handle type="target" id="l" position={Position.Left} style={{ opacity: 0 }} />
      <Handle type="target" id="t" position={Position.Top} style={{ opacity: 0 }} />
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="truncate font-medium text-ink" title={n.name}>
            {n.ref && <span className="mr-1 font-mono text-ink-muted">{n.ref}</span>}{n.name}
          </div>
          <div className="text-[11px] text-ink-muted">{COLUMN_TEXT[n.column]}{n.category ? ` · ${n.category.replace(/_/g, " ")}` : ""}</div>
        </div>
        <span className="shrink-0 rounded border px-1.5 py-0.5 font-mono text-[11px] text-ink" style={{ borderColor: border }}>
          {n.domain.label}
        </span>
      </div>
      {(n.ai_suggested || n.status.length > 0) && (
        <div className="mt-1.5 flex flex-wrap items-center gap-1">
          {n.ai_suggested && (
            <span className="inline-flex items-center gap-1 rounded-full border border-dashed border-ink-muted px-1.5 py-0.5 text-[11px] font-medium text-ink">
              <Sparkle size={11} /> AI suggested
            </span>
          )}
          <RuleBadges items={n.status} />
        </div>
      )}
      <Handle type="source" id="r" position={Position.Right} style={{ opacity: 0 }} />
      <Handle type="source" id="b" position={Position.Bottom} style={{ opacity: 0 }} />
    </div>
  );
}
const nodeTypes = { block: Block };

const edgeText = (e: BlockEdge) =>
  [e.label === e.kind ? SIGNAL_STYLE[e.kind].text : e.label, e.badges.map((b) => b.ref).join(", ")].filter(Boolean).join(" · ");

function toFlowEdges(edges: BlockEdge[], positions: Map<string, { x: number; y: number }>): Edge[] {
  return edges.map((e) => {
    const s = SIGNAL_STYLE[e.kind];
    const power = e.kind === "power";
    const leftToRight = (positions.get(e.source)?.x ?? 0) <= (positions.get(e.target)?.x ?? 0);
    return {
      id: e.id, source: e.source, target: e.target,
      sourceHandle: power ? "b" : leftToRight ? "r" : "b", targetHandle: power ? "t" : leftToRight ? "l" : "t",
      type: "smoothstep", label: edgeText(e),
      labelStyle: { fontSize: 10, fill: "var(--color-ink)" }, labelBgStyle: { fill: "var(--color-surface)" },
      labelBgPadding: [4, 2] as [number, number],
      markerEnd: power || e.kind === "unresolved" ? undefined : { type: MarkerType.ArrowClosed, color: s.stroke, width: 14, height: 14 },
      style: { stroke: s.stroke, strokeWidth: s.width, strokeDasharray: s.dash },
    };
  });
}

function Canvas({ diagram, selected, onSelect, hovered, setHovered }: {
  diagram: Diagram; selected: string | null; onSelect: (ref: string) => void;
  hovered: string | null; setHovered: (id: string | null) => void;
}) {
  const initial = useMemo<Node<NodeData>[]>(() => diagram.nodes.map((n) => ({
    id: n.id, type: "block", position: n.position, data: { node: n, selected: false, hovered: false },
  })), [diagram]);
  const [nodes, setNodes, onNodesChange] = useNodesState(initial);
  const { fitView } = useReactFlow();
  const shown = useMemo(() => nodes.map((n) => ({
    ...n, data: { ...n.data, selected: n.id === selected, hovered: n.id === hovered },
  })), [nodes, selected, hovered]);
  const positions = useMemo(() => new Map(nodes.map((n) => [n.id, n.position])), [nodes]);
  const edges = useMemo(() => toFlowEdges(diagram.edges, positions), [diagram.edges, positions]);
  const reset = useCallback(() => {
    setNodes(initial);
    window.requestAnimationFrame(() => fitView({ padding: 0.15 }));
  }, [initial, setNodes, fitView]);

  return (
    <div className="relative h-[560px] rounded-xl border border-sand bg-surface">
      <div className="absolute right-2 top-2 z-10 flex gap-1.5">
        <button type="button" className="btn-secondary px-2.5 py-1 text-xs" onClick={() => fitView({ padding: 0.15 })}>Fit to view</button>
        <button type="button" className="btn-secondary px-2.5 py-1 text-xs" onClick={reset}>Reset layout</button>
      </div>
      <ReactFlow nodes={shown} edges={edges} nodeTypes={nodeTypes} onNodesChange={onNodesChange}
        connectionMode={ConnectionMode.Loose} nodesConnectable={false} fitView fitViewOptions={{ padding: 0.08 }}
        minZoom={0.2} proOptions={{ hideAttribution: true }}
        onNodeClick={(_, n) => onSelect(n.id)} onNodeMouseEnter={(_, n) => setHovered(n.id)}
        onNodeMouseLeave={() => setHovered(null)}>
        <Background gap={16} color="var(--color-sand)" />
      </ReactFlow>
    </div>
  );
}

function Legend({ diagram }: { diagram: Diagram }) {
  const kinds = [...new Set(diagram.edges.map((e) => e.kind))] as SignalKind[];
  const domains = [...new Set(diagram.nodes.map((n) => n.domain.key))];
  return (
    <div className="flex flex-wrap gap-x-5 gap-y-1.5 text-xs text-ink">
      {kinds.map((k) => <span key={k} className="flex items-center gap-1.5"><LineSample kind={k} /> {SIGNAL_STYLE[k].text}</span>)}
      {domains.map((d) => (
        <span key={d} className="flex items-center gap-1.5">
          <span className="inline-block h-3 w-4 rounded-sm border-2" style={{ borderColor: DOMAIN_BORDER[d] }} /> {diagram.legend.domains[d] ?? d}
        </span>
      ))}
      {diagram.nodes.some((n) => n.ai_suggested) && (
        <span className="flex items-center gap-1.5"><span className="inline-block h-3 w-4 rounded-sm border-2 border-dashed border-ink-muted" /> AI suggested: check by hand</span>
      )}
      <span className="text-ink-muted">{diagram.legend.ground}</span>
    </div>
  );
}

export default function BlockDiagram({ diagram, selected, onSelect }: {
  diagram: Diagram; selected: string | null; onSelect: (ref: string) => void;
}) {
  const [hovered, setHovered] = useState<string | null>(null);
  const byId = useMemo(() => new Map(diagram.nodes.map((n) => [n.id, n])), [diagram]);
  const focus = byId.get(hovered ?? selected ?? "") ?? null;
  const nameOf = (id: string) => byId.get(id)?.ref ?? id;

  return (
    <div className="space-y-3">
      <Legend diagram={diagram} />
      <div className="grid gap-3 min-[1900px]:grid-cols-[minmax(0,1fr)_260px]">
        <ReactFlowProvider>
          <Canvas diagram={diagram} selected={selected} onSelect={onSelect} hovered={hovered} setHovered={setHovered} />
        </ReactFlowProvider>
        <aside className="card space-y-2 p-3 text-xs min-[1900px]:block" aria-live="polite">
          <h3 className="text-sm font-medium">Part details</h3>
          {focus ? (
            <dl className="space-y-1.5">
              <div><dt className="text-ink-muted">Part</dt><dd className="font-medium">{focus.ref ? `${focus.ref} · ` : ""}{focus.name}</dd></div>
              <div><dt className="text-ink-muted">Catalogue id</dt><dd className="font-mono">{focus.component_id ?? "not in the catalogue"}</dd></div>
              <div><dt className="text-ink-muted">Voltage domain</dt><dd>{focus.domain.label}</dd></div>
              <div><dt className="text-ink-muted">Connected nets</dt><dd className="font-mono">{focus.nets.length ? focus.nets.join(", ") : "none"}</dd></div>
              {focus.status.length > 0 && (
                <div><dt className="text-ink-muted">Checks</dt>
                  <dd className="space-y-1">{focus.status.map((s) => <p key={s.rule_id + s.status}><RuleBadges items={[s]} /> <span className="mt-0.5 block">{s.message}</span></p>)}</dd></div>
              )}
              {focus.function && <div><dt className="text-ink-muted">Function</dt><dd>{focus.function}</dd></div>}
            </dl>
          ) : <p className="text-ink-muted">Hover a block for its details; click it to select the part in the Parts and Wiring tabs.</p>}
        </aside>
      </div>

      {(diagram.build_materials.length > 0 || diagram.unplaced_passives.length > 0) && (
        <div className="space-y-1 text-xs text-ink">
          {diagram.build_materials.length > 0 && (
            <p><span className="font-medium">Build materials</span> (not drawn): {diagram.build_materials.map((b) => `${b.ref} ${b.name}`).join(", ")}</p>
          )}
          {diagram.unplaced_passives.length > 0 && (
            <p><span className="font-medium">Not on any wire</span>: {diagram.unplaced_passives.map((b) => `${b.ref} ${b.name} (${b.reason})`).join("; ")}</p>
          )}
        </div>
      )}

      <details className="card p-3 text-sm">
        <summary className="cursor-pointer font-medium">Connections as a table (text version of the diagram)</summary>
        <table className="data-table mt-2 text-xs">
          <thead><tr><th className="px-3 py-1.5">From</th><th className="px-3 py-1.5">To</th><th className="px-3 py-1.5">Type</th>
            <th className="px-3 py-1.5">Nets</th><th className="px-3 py-1.5">On this wire</th></tr></thead>
          <tbody>
            {diagram.edges.map((e) => (
              <tr key={e.id} className={selected && (e.source === selected || e.target === selected) ? "bg-brand-tint" : ""}>
                <td className="px-3 py-1.5 font-mono">{nameOf(e.source)}</td>
                <td className="px-3 py-1.5 font-mono">{nameOf(e.target)}</td>
                <td className="px-3 py-1.5"><span className="inline-flex items-center gap-1.5"><LineSample kind={e.kind} />{edgeText({ ...e, badges: [] })}</span></td>
                <td className="px-3 py-1.5 font-mono">{e.nets.join(", ")}</td>
                <td className="px-3 py-1.5">{[...e.badges.map((b) => `${b.ref} ${b.name}`), ...(e.reasons ?? [])].join("; ") || "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </div>
  );
}
