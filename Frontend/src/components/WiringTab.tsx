import { useMemo } from "react";
import ReactFlow, {
  Background, ConnectionMode, Controls, Handle, Position,
  type Edge, type Node, type NodeProps,
} from "reactflow";
import "reactflow/dist/style.css";
import { NET_COLOUR, NET_DASH, netKind } from "../format";
import type { Component, Connection, GenerateResponse } from "../types";
import { ProvenanceBadge } from "./Provenance";
import { StatusBadge } from "./StatusBadge";

interface Props {
  result: GenerateResponse;
  catalogue: Component[];
  selectedRef?: string | null; // a part picked in the Architecture tab: its node and wires are highlighted
}

interface PartNodeData {
  selected?: boolean;
  ref: string;
  name: string;
  pins: string[];
  side: "left" | "right";
}

const NODE_WIDTH = 190;
const HEADER = 44;
const ROW = 22;
const GAP = 28;
const COLUMN_X = { left: 0, right: 420 };
const UNRESOLVED = "var(--color-warn)"; // a state (could not be built from catalogue data), shown dashed + labelled

function PartNode({ data }: NodeProps<PartNodeData>) {
  const position = data.side === "right" ? Position.Right : Position.Left;
  return (
    <div className={`rounded-lg border bg-surface text-xs shadow-sm ${data.selected ? "border-copper ring-2 ring-copper" : "border-sand-strong"}`} style={{ width: NODE_WIDTH }}>
      <div className="border-b border-sand bg-bg px-2 py-1.5" style={{ height: HEADER }}>
        <div className="font-mono font-semibold">{data.ref}</div>
        <div className="truncate text-ink-muted" title={data.name}>{data.name}</div>
      </div>
      {data.pins.map((pin) => (
        <div key={pin} className={`relative flex items-center px-2 ${data.side === "right" ? "justify-end" : ""}`} style={{ height: ROW }}>
          <span className="font-mono">{pin}</span>
          {/* One handle per pin; ConnectionMode.Loose lets an edge end on any handle. */}
          <Handle type="source" id={pin} position={position} style={{ width: 6, height: 6, background: "var(--color-ink-muted)" }} />
        </div>
      ))}
    </div>
  );
}

const nodeTypes = { part: PartNode };

function layout(result: GenerateResponse, names: Map<string, string>): { nodes: Node<PartNodeData>[]; edges: Edge[] } {
  const pins = new Map<string, string[]>();
  const addPin = (ref: string, pin: string) => {
    const list = pins.get(ref) ?? [];
    if (!list.includes(pin)) list.push(pin);
    pins.set(ref, list);
  };
  result.wiring.forEach((c) => { addPin(c.from_ref, c.from_pin); addPin(c.to_ref, c.to_pin); });

  const controller = result.parts.find((p) => p.role === "controller")?.ref;
  const partName = new Map(result.parts.map((p) => [p.ref ?? p.role, names.get(p.component_id) ?? p.component_id]));
  const order = [...result.parts.map((p) => p.ref ?? p.role), ...pins.keys()]
    .filter((ref, i, all) => all.indexOf(ref) === i && pins.has(ref));

  const y = { left: 0, right: 0 };
  const nodes = order.map((ref): Node<PartNodeData> => {
    const side = ref === controller ? "right" : "left"; // controller column on the left, its pins face right
    const column = ref === controller ? "left" : "right";
    const node: Node<PartNodeData> = {
      id: ref, type: "part", position: { x: COLUMN_X[column], y: y[column] },
      data: { ref, name: partName.get(ref) ?? ref, pins: pins.get(ref)!, side },
    };
    y[column] += HEADER + ROW * pins.get(ref)!.length + GAP;
    return node;
  });

  const edges = result.wiring.map((c: Connection, i): Edge => ({
    id: `e${i}`, source: c.from_ref, sourceHandle: c.from_pin, target: c.to_ref, targetHandle: c.to_pin,
    type: "smoothstep", label: c.unresolved ? `${c.net} (unresolved)` : c.net, labelStyle: { fontSize: 9 },
    style: c.unresolved
      ? { stroke: UNRESOLVED, strokeWidth: 1.5, strokeDasharray: "5 4" }
      : { stroke: NET_COLOUR[netKind(c.net)], strokeWidth: netKind(c.net) === "power" ? 2 : 1.5,
          strokeDasharray: NET_DASH[netKind(c.net)] },
  }));
  return { nodes, edges };
}

export default function WiringTab({ result, catalogue, selectedRef = null }: Props) {
  const names = useMemo(() => new Map(catalogue.map((c) => [c.id, c.name])), [catalogue]);
  const graph = useMemo(() => layout(result, names), [result, names]);
  const nodes = useMemo(() => graph.nodes.map((n) => ({ ...n, data: { ...n.data, selected: n.id === selectedRef } })),
    [graph.nodes, selectedRef]);
  const edges = graph.edges;
  const touches = (c: Connection) => !!selectedRef && (c.from_ref === selectedRef || c.to_ref === selectedRef);
  const labelled = result.wiring.some((c) => c.provenance);
  const unresolved = result.wiring.some((c) => c.unresolved);

  return (
    <div className="space-y-5">
      <div className="flex gap-4 text-xs text-ink-muted">
        {(["power", "ground", "signal"] as const).map((k) => (
          <span key={k} className="flex items-center gap-1.5">
            <span className="inline-block w-5 border-t-2" style={{ borderColor: NET_COLOUR[k], borderStyle: NET_DASH[k] ? "dashed" : "solid" }} /> {k}
          </span>
        ))}
        {result.wiring.some((c) => c.unresolved) && (
          <span className="flex items-center gap-1.5">
            <span className="inline-block w-5 border-t-2 border-dashed" style={{ borderColor: UNRESOLVED }} /> unresolved: check by hand
          </span>
        )}
      </div>

      <div className="h-[480px] rounded-xl border border-sand bg-surface">
        <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} connectionMode={ConnectionMode.Loose}
          fitView nodesConnectable={false} proOptions={{ hideAttribution: true }} minZoom={0.2}>
          <Background gap={16} color="var(--color-sand)" />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>

      <table className="data-table card overflow-hidden">
        <thead className="text-xs uppercase tracking-wide">
          <tr><th className="px-3 py-2">From</th><th className="px-3 py-2">To</th><th className="px-3 py-2">Net</th>
            {labelled && <th className="px-3 py-2">Source</th>}
            {unresolved && <th className="px-3 py-2">Status</th>}</tr>
        </thead>
        <tbody className="font-mono text-xs">
          {result.wiring.map((c, i) => (
            <tr key={i} className={c.unresolved ? "bg-warn-tint" : touches(c) ? "bg-copper-tint" : ""}
              aria-current={touches(c) || undefined}>
              <td className="px-3 py-1.5">{c.from_ref}.{c.from_pin}</td>
              <td className="px-3 py-1.5">{c.to_ref}.{c.to_pin}</td>
              <td className="px-3 py-1.5">
                <span className="inline-flex items-center gap-1.5 font-semibold" style={{ color: NET_COLOUR[netKind(c.net)] }}>
                  <span className="inline-block h-2 w-2 rounded-full" style={{ background: NET_COLOUR[netKind(c.net)] }} />
                  {c.net}
                </span>
              </td>
              {labelled && <td className="px-3 py-1.5 font-sans"><ProvenanceBadge value={c.provenance} /></td>}
              {unresolved && (
                <td className="px-3 py-1.5 font-sans">
                  {c.unresolved ? (
                    <span className="flex flex-col gap-0.5"><StatusBadge status="WARN" label="Unresolved" />
                      <span className="text-xs text-ink">{c.reason ?? "no catalogue data"}</span></span>
                  ) : <StatusBadge status="PASS" label="OK" />}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
