import { useMemo } from "react";
import ReactFlow, {
  Background, ConnectionMode, Controls, Handle, Position,
  type Edge, type Node, type NodeProps,
} from "reactflow";
import "reactflow/dist/style.css";
import { NET_COLOUR, netKind } from "../format";
import type { Component, Connection, GenerateResponse } from "../types";
import { ProvenanceBadge } from "./Provenance";

interface Props {
  result: GenerateResponse;
  catalogue: Component[];
}

interface PartNodeData {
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
const UNRESOLVED = "#d97706"; // amber: catalogue data could not build this wire

function PartNode({ data }: NodeProps<PartNodeData>) {
  const position = data.side === "right" ? Position.Right : Position.Left;
  return (
    <div className="rounded-md border border-slate-300 bg-white text-xs shadow-sm" style={{ width: NODE_WIDTH }}>
      <div className="border-b border-slate-200 bg-slate-50 px-2 py-1.5" style={{ height: HEADER }}>
        <div className="font-mono font-semibold">{data.ref}</div>
        <div className="truncate text-slate-500" title={data.name}>{data.name}</div>
      </div>
      {data.pins.map((pin) => (
        <div key={pin} className={`relative flex items-center px-2 ${data.side === "right" ? "justify-end" : ""}`} style={{ height: ROW }}>
          <span className="font-mono">{pin}</span>
          {/* One handle per pin; ConnectionMode.Loose lets an edge end on any handle. */}
          <Handle type="source" id={pin} position={position} style={{ width: 6, height: 6, background: "#64748b" }} />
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
      : { stroke: NET_COLOUR[netKind(c.net)], strokeWidth: 1.5 },
  }));
  return { nodes, edges };
}

export default function WiringTab({ result, catalogue }: Props) {
  const names = useMemo(() => new Map(catalogue.map((c) => [c.id, c.name])), [catalogue]);
  const { nodes, edges } = useMemo(() => layout(result, names), [result, names]);
  const labelled = result.wiring.some((c) => c.provenance);
  const unresolved = result.wiring.some((c) => c.unresolved);

  return (
    <div className="space-y-5">
      <div className="flex gap-4 text-xs text-slate-500">
        {(["power", "ground", "signal"] as const).map((k) => (
          <span key={k} className="flex items-center gap-1.5">
            <span className="inline-block h-0.5 w-5" style={{ background: NET_COLOUR[k] }} /> {k}
          </span>
        ))}
        {result.wiring.some((c) => c.unresolved) && (
          <span className="flex items-center gap-1.5">
            <span className="inline-block w-5 border-t-2 border-dashed" style={{ borderColor: UNRESOLVED }} /> unresolved: check by hand
          </span>
        )}
      </div>

      <div className="h-[480px] rounded-lg border border-slate-200 bg-white">
        <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} connectionMode={ConnectionMode.Loose}
          fitView nodesConnectable={false} proOptions={{ hideAttribution: true }} minZoom={0.2}>
          <Background gap={16} color="#e2e8f0" />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>

      <table className="w-full rounded-lg border border-slate-200 bg-white text-sm">
        <thead className="bg-slate-50 text-left text-xs uppercase tracking-wide text-slate-500">
          <tr><th className="px-3 py-2">From</th><th className="px-3 py-2">To</th><th className="px-3 py-2">Net</th>
            {labelled && <th className="px-3 py-2">Source</th>}
            {unresolved && <th className="px-3 py-2">Status</th>}</tr>
        </thead>
        <tbody className="font-mono text-xs">
          {result.wiring.map((c, i) => (
            <tr key={i} className={`border-t border-slate-100 ${c.unresolved ? "bg-amber-50" : ""}`}>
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
                <td className="px-3 py-1.5 font-sans text-amber-800">{c.unresolved ? `UNRESOLVED: ${c.reason ?? "no catalogue data"}` : "ok"}</td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
