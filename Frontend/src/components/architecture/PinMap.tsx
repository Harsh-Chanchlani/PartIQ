/** Pin map: the controller's headers (SVG) and a sortable pin table; hovering either highlights the other. */
import { useMemo, useState } from "react";
import type { ControllerPin, PinHeader, PinView } from "../../types";
import { StatusBadge } from "../StatusBadge";
import { LineSample, SIGNAL_STYLE } from "./shared";

const PITCH = 26;
const R = 7;
const OUT_W = 190; // room for part labels left / right of a vertical header
const OUT_H = 120; // room for part labels above / below a horizontal header
const BOARD_PAD = 22;
const HEADER_GAP = 18;

interface Placed { x: number; y: number; side: PinHeader["side"]; label: string; pin: ControllerPin | null; alias: boolean; key: string }

function place(view: PinView, byName: Map<string, ControllerPin>) {
  const sides = { top: [] as PinHeader[], bottom: [] as PinHeader[], left: [] as PinHeader[], right: [] as PinHeader[] };
  view.headers.forEach((h) => sides[h.side].push(h));
  const span = (hs: PinHeader[]) => hs.reduce((n, h) => n + h.positions.length * PITCH, 0) + Math.max(0, hs.length - 1) * HEADER_GAP;
  const horizontal = Math.max(span(sides.top), span(sides.bottom));
  const vertical = Math.max(span(sides.left), span(sides.right));
  const boardW = Math.max(horizontal + 2 * BOARD_PAD, sides.left.length || sides.right.length ? 250 : 0, 250);
  const boardH = Math.max(vertical + 2 * BOARD_PAD, sides.top.length || sides.bottom.length ? 170 : 0, 120);
  const ox = sides.left.length || sides.right.length ? OUT_W : 40;
  const oy = sides.top.length || sides.bottom.length ? OUT_H : 30;
  const placed: Placed[] = [];
  const lay = (hs: PinHeader[], side: PinHeader["side"]) => {
    let cursor = BOARD_PAD;
    hs.forEach((h) => {
      h.positions.forEach((pos, i) => {
        const target = pos.alias_of ?? pos.pin;
        const along = cursor + i * PITCH + PITCH / 2;
        const x = side === "left" ? ox + 16 : side === "right" ? ox + boardW - 16 : ox + along;
        const y = side === "top" ? oy + 16 : side === "bottom" ? oy + boardH - 16 : oy + along;
        placed.push({ x, y, side, label: pos.label, pin: target ? byName.get(target) ?? null : null, alias: !!pos.alias_of, key: `${h.id}-${i}` });
      });
      cursor += h.positions.length * PITCH + HEADER_GAP;
    });
  };
  (Object.keys(sides) as PinHeader["side"][]).forEach((s) => lay(sides[s], s));
  const width = ox * 2 + boardW;
  const height = oy * 2 + boardH;
  return { placed, ox, oy, boardW, boardH, width, height };
}

const partText = (p: ControllerPin) => p.connections
  .map((c) => (c.ref ? `${c.ref}.${c.part_pin}${c.through?.length ? ` → ${c.through.join(", ")}` : ""}` : c.net)).join(", ");
const signalText = (p: ControllerPin) => [...new Set(p.connections.map((c) => c.signal))].join(", ");

function tooltip(p: ControllerPin | null, label: string): string {
  if (!p) return `${label}: not in the catalogue pin list`;
  const lines = [`${label} = ${p.name} (${p.kind})`];
  if (p.used) p.connections.forEach((c) => lines.push(`→ ${c.ref ? `${c.ref}.${c.part_pin}` : "no part"} · ${c.signal} · net ${c.net}`));
  else lines.push("unused");
  p.restrictions.forEach((r) => lines.push(`⚠ ${r.reason} (catalogue ${r.table}${r.source_page ? `, p.${r.source_page}` : ""})`));
  if (p.capabilities.length) lines.push(`can do: ${p.capabilities.join(", ")}`);
  return lines.join("\n");
}

function Drawing({ view, hovered, setHovered }: { view: PinView; hovered: string | null; setHovered: (n: string | null) => void }) {
  const byName = useMemo(() => new Map(view.pins.map((p) => [p.name, p])), [view]);
  const g = useMemo(() => place(view, byName), [view, byName]);
  return (
    <svg viewBox={`0 0 ${g.width} ${g.height}`} className="h-auto w-full max-w-[760px] overflow-visible" role="img"
      aria-label={`Header drawing of ${view.board?.name ?? "the controller"}; the table lists every pin`}>
      <defs>
        <pattern id="hatch" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
          <rect width="5" height="5" fill="var(--color-sand-soft)" />
          <line x1="0" y1="0" x2="0" y2="5" stroke="var(--color-ink-muted)" strokeWidth="1.6" />
        </pattern>
      </defs>
      <rect x={g.ox} y={g.oy} width={g.boardW} height={g.boardH} rx="10" fill="var(--color-bg)" stroke="var(--color-sand-strong)" strokeWidth="1.5" />
      <text x={g.ox + g.boardW / 2} y={g.oy + g.boardH / 2} textAnchor="middle" fontSize="13" fontWeight="600" fill="var(--color-ink)">
        {view.board?.name}
      </text>
      <text x={g.ox + g.boardW / 2} y={g.oy + g.boardH / 2 + 16} textAnchor="middle" fontSize="10" fill="var(--color-ink-muted)">
        {view.controller_ref}
      </text>
      {g.placed.map((p) => {
        const pin = p.pin;
        const used = !!pin?.used;
        const restricted = !!pin?.restricted;
        const active = pin && hovered === pin.name;
        const fill = used ? (pin!.connections[0] ? SIGNAL_STYLE[pin!.connections[0].signal].stroke : "var(--color-brand)")
          : restricted ? "url(#hatch)" : "var(--color-surface)";
        const stroke = active ? "var(--color-copper)" : used ? "var(--color-ink)" : restricted ? "var(--color-ink-muted)" : "var(--color-sand-strong)";
        const vertical = p.side === "left" || p.side === "right";
        const inner = p.side === "left" ? { x: p.x + 12, y: p.y + 3.5, anchor: "start" as const }
          : p.side === "right" ? { x: p.x - 12, y: p.y + 3.5, anchor: "end" as const }
          : { x: p.x, y: p.side === "top" ? p.y + 14 : p.y - 14, anchor: (p.side === "top" ? "start" : "end") as "start" | "end" };
        const outer = p.side === "left" ? { x: p.x - 13, y: p.y + 3.5, anchor: "end" as const }
          : p.side === "right" ? { x: p.x + 13, y: p.y + 3.5, anchor: "start" as const }
          : { x: p.x, y: p.side === "top" ? p.y - 12 : p.y + 12, anchor: "start" as const };
        return (
          <g key={p.key} onMouseEnter={() => pin && setHovered(pin.name)} onMouseLeave={() => setHovered(null)}
            className={pin ? "cursor-pointer" : undefined}>
            <title>{tooltip(pin, p.label)}</title>
            <circle cx={p.x} cy={p.y} r={R} fill={fill} stroke={stroke} strokeWidth={active ? 3 : 1.5}
              strokeDasharray={p.alias || !pin ? "2 2" : undefined} />
            <text x={inner.x} y={inner.y} fontSize="10" fontFamily="ui-monospace, monospace" textAnchor={inner.anchor}
              fill={pin ? "var(--color-ink)" : "var(--color-ink-muted)"}
              transform={vertical ? undefined : `rotate(90 ${inner.x} ${inner.y})`}>
              {p.label}
            </text>
            {used && !p.alias && (
              <text x={outer.x} y={outer.y} fontSize="10" textAnchor={outer.anchor} fill="var(--color-ink)"
                transform={vertical ? undefined : `rotate(${p.side === "top" ? -55 : 55} ${outer.x} ${outer.y})`}>
                {partText(pin!).slice(0, 22)} · {signalText(pin!)}
              </text>
            )}
          </g>
        );
      })}
    </svg>
  );
}

type SortKey = "pin" | "part" | "signal" | "net";

export default function PinMap({ view }: { view: PinView }) {
  const [hovered, setHovered] = useState<string | null>(null);
  const [sort, setSort] = useState<{ key: SortKey; asc: boolean }>({ key: "pin", asc: true });
  const order = useMemo(() => new Map(view.pins.map((p, i) => [p.name, i])), [view]);
  const rows = useMemo(() => {
    const value = (r: PinView["rows"][number]): string | number => sort.key === "pin" ? order.get(r.pin) ?? 0
      : sort.key === "part" ? `${r.ref ?? ""}.${r.part_pin ?? ""}` : sort.key === "signal" ? r.signal : r.net;
    return [...view.rows].sort((a, b) => {
      const [x, y] = [value(a), value(b)];
      const c = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y), undefined, { numeric: true });
      return sort.asc ? c : -c;
    });
  }, [view.rows, sort, order]);
  if (!view.board) return <p className="text-sm text-ink-muted">{view.note ?? "No controller in this design."}</p>;
  const restricted = view.pins.filter((p) => p.restricted);
  const offHeader = (view.off_header ?? []).map((n) => view.pins.find((p) => p.name === n)!).filter(Boolean);
  const th = (key: SortKey, text: string) => (
    <th className="px-3 py-1.5" aria-sort={sort.key === key ? (sort.asc ? "ascending" : "descending") : "none"}>
      <button type="button" className="font-medium hover:underline"
        onClick={() => setSort((s) => ({ key, asc: s.key === key ? !s.asc : true }))}>
        {text}{sort.key === key ? (sort.asc ? " ▲" : " ▼") : ""}
      </button>
    </th>
  );

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5 text-xs text-ink">
        <span className="flex items-center gap-1.5"><svg width="16" height="16" aria-hidden="true"><circle cx="8" cy="8" r="6" fill="var(--color-brand)" stroke="var(--color-ink)" /></svg> used (filled, colour = signal type)</span>
        <span className="flex items-center gap-1.5"><svg width="16" height="16" aria-hidden="true"><circle cx="8" cy="8" r="6" fill="var(--color-surface)" stroke="var(--color-sand-strong)" strokeWidth="1.5" /></svg> free</span>
        <span className="flex items-center gap-1.5"><svg width="16" height="16" aria-hidden="true"><defs><pattern id="hatch-l" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="4" height="4" fill="var(--color-sand-soft)" /><line x1="0" y1="0" x2="0" y2="4" stroke="var(--color-ink-muted)" strokeWidth="1.4" /></pattern></defs><circle cx="8" cy="8" r="6" fill="url(#hatch-l)" stroke="var(--color-ink-muted)" /></svg> restricted (hover for the reason)</span>
        <span className="flex items-center gap-1.5"><svg width="16" height="16" aria-hidden="true"><circle cx="8" cy="8" r="6" fill="none" stroke="var(--color-ink-muted)" strokeDasharray="2 2" strokeWidth="1.5" /></svg> second header pin for the same signal / not in catalogue</span>
        {view.wifi && <span className="text-ink-muted">Wi-Fi is on: ADC2 pins cannot read analog inputs.</span>}
      </div>
      {!view.board.verified && (
        <p className="text-xs text-ink-muted">
          {view.board.generic ? view.board.note
            : `Header order from ${view.board.source ?? "the common pinout"}; not yet checked against a board. ${view.board.note ?? ""}`}
        </p>
      )}

      <div className="space-y-4">
        <div className="card flex justify-center overflow-x-auto p-3"><Drawing view={view} hovered={hovered} setHovered={setHovered} /></div>
        <div className="space-y-3">
          <table className="data-table card overflow-hidden text-xs">
            <caption className="sr-only">Controller pin, the part pin it connects to, signal type and net</caption>
            <thead><tr>{th("pin", "Pin")}{th("part", "Part pin")}{th("signal", "Signal")}{th("net", "Net")}</tr></thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={`${r.pin}-${r.ref}-${r.part_pin}-${i}`} className={hovered === r.pin ? "bg-copper-tint" : ""}
                  onMouseEnter={() => setHovered(r.pin)} onMouseLeave={() => setHovered(null)}>
                  <td className="px-3 py-1.5 font-mono">{r.pin}{r.labels.length > 0 && r.labels[r.labels.length - 1] !== r.pin
                    ? <span className="text-ink-muted"> ({r.labels.join(" / ")})</span> : null}</td>
                  <td className="px-3 py-1.5 font-mono">{r.ref ? `${r.ref}.${r.part_pin}` : "—"}
                    {r.through && r.through.length > 0 && <span className="text-ink-muted"> → {r.through.join(", ")}</span>}
                    {r.part_name && <span className="block font-sans text-ink-muted">{r.part_name}</span>}</td>
                  <td className="px-3 py-1.5"><span className="inline-flex items-center gap-1.5"><LineSample kind={r.signal} />{SIGNAL_STYLE[r.signal].text}</span></td>
                  <td className="px-3 py-1.5 font-mono">{r.net}</td>
                </tr>
              ))}
              {rows.length === 0 && <tr><td colSpan={4} className="px-3 py-4 text-center text-ink-muted">No controller pin is wired yet.</td></tr>}
            </tbody>
          </table>

          {restricted.length > 0 && (
            <div className="card p-3 text-xs">
              <h3 className="mb-1.5 text-sm font-medium">Restricted pins</h3>
              <ul className="space-y-1">
                {restricted.map((p) => (
                  <li key={p.name} className={hovered === p.name ? "rounded bg-copper-tint" : ""}
                    onMouseEnter={() => setHovered(p.name)} onMouseLeave={() => setHovered(null)}>
                    <span className="font-mono font-medium">{p.name}</span>
                    {p.used && <span className="ml-1.5"><StatusBadge status={p.restrictions.some((r) => r.code === "forbidden") ? "FAIL" : "WARN"} label="in use" /></span>}
                    {p.restrictions.map((r) => <span key={r.code} className="block text-ink">{r.reason} <span className="text-ink-muted">(catalogue {r.table}{r.source_page ? `, p.${r.source_page}` : ""})</span></span>)}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {offHeader.length > 0 && (
            <p className="text-xs text-ink"><span className="font-medium">Not on the headers</span> (in the catalogue only): {offHeader.map((p) => p.name).join(", ")}</p>
          )}
          {view.unknown_pins.length > 0 && (
            <p className="text-xs text-ink"><StatusBadge status="WARN" label="Unknown pins" /> wires name pins the catalogue does not list: {view.unknown_pins.join(", ")}</p>
          )}
        </div>
      </div>
    </div>
  );
}
