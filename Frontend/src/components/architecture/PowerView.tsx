/** Power view: supply → regulator → rails → consumers, budget bars, R01 per consumer, R09 + review side panel. */
import type { PowerConsumer, PowerRail, PowerTree, PowerTreeNode, SpecCurrent } from "../../types";
import { StatusBadge } from "../StatusBadge";
import { RuleBadges, shortRule, sourceText } from "./shared";

const ma = (v: number) => `${v < 1 ? v.toPrecision(2) : Number(v.toFixed(2))} mA`;

function Current({ label, value }: { label: string; value: SpecCurrent | null }) {
  if (!value) return null;
  const src = sourceText(value);
  return (
    <span className="whitespace-nowrap">
      {label} <span className="nums font-medium">{ma(value.ma)}</span>
      <span className="text-ink-muted"> ({value.field}{src ? `, ${src}` : ""}{value.verified ? "" : ", not verified"})</span>
    </span>
  );
}

function Consumer({ c, selected, onSelect }: { c: PowerConsumer; selected: boolean; onSelect: (ref: string) => void }) {
  return (
    <li className={`rounded-md border px-2.5 py-2 text-xs ${selected ? "border-copper bg-copper-tint" : "border-sand bg-surface"}`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <button type="button" onClick={() => onSelect(c.ref)} className="text-left font-medium text-ink hover:underline">
          <span className="font-mono text-ink-muted">{c.ref}</span> {c.name} <span className="font-mono text-ink-muted">.{c.pin}</span>
        </button>
        {c.r01 ? <RuleBadges items={[c.r01]} /> : <span className="text-ink-muted">R01 not run for this pin</span>}
      </div>
      {c.note && <p className="mt-0.5 text-ink-muted">{c.note}</p>}
      <div className="mt-1 flex flex-wrap gap-x-4 gap-y-0.5">
        {c.current ? <Current label="Budget:" value={c.current} /> : <span className="font-medium text-unknown">{c.unknown}</span>}
        {c.typical && c.typical.field !== c.current?.field && <Current label="Typical:" value={c.typical} />}
        {c.max && c.max.field !== c.current?.field && <Current label="Max:" value={c.max} />}
      </div>
      <p className="mt-0.5">
        Allowed supply: <span className={c.allowed.low == null ? "font-medium text-unknown" : "nums"}>{c.allowed.label}</span>
      </p>
      {c.r01 && c.r01.status !== "PASS" && <p className="mt-0.5 text-ink-muted">{c.r01.message}</p>}
    </li>
  );
}

function BudgetBar({ rail }: { rail: PowerRail }) {
  const b = rail.budget;
  const cap = b.capacity_ma;
  const pct = cap ? Math.min(100, (b.known_ma / cap) * 100) : 0;
  return (
    <div className="space-y-1 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <span>Known load <span className="nums font-medium">{ma(b.known_ma)}</span>
          {cap != null ? <> of <span className="nums font-medium">{ma(cap)}</span></> : null}</span>
        {b.partial && <StatusBadge status="UNKNOWN" label="partial" />}
        {b.over && <StatusBadge status="FAIL" label="over capacity" />}
      </div>
      {cap != null ? (
        <div className="h-2.5 w-full max-w-md overflow-hidden rounded-full border border-sand-strong bg-sand-soft"
          role="img" aria-label={`${ma(b.known_ma)} of ${ma(cap)}${b.partial ? ", partial" : ""}`}>
          <div className={`h-full ${b.over ? "bg-fail" : "bg-brand"}`} style={{ width: `${pct}%` }} />
        </div>
      ) : <p className="font-medium text-unknown">{rail.capacity_unknown}</p>}
      {b.partial && <p className="text-ink-muted">Not counted: {b.unknown.join("; ")}</p>}
    </div>
  );
}

function TreeNode({ node, rails, selected, onSelect }: {
  node: PowerTreeNode; rails: Map<string, PowerRail>; selected: string | null; onSelect: (ref: string) => void;
}) {
  const children = node.children.length > 0 && (
    <ul className="ml-3 mt-2 space-y-2 border-l-2 border-sand pl-3">
      {node.children.map((c) => <li key={c.id}><TreeNode node={c} rails={rails} selected={selected} onSelect={onSelect} /></li>)}
    </ul>
  );
  if (node.type === "rail") {
    const rail = rails.get(node.rail_id!)!;
    return (
      <div className="space-y-2">
        <div className="rounded-lg border border-sand-strong bg-bg p-2.5">
          <div className="text-sm font-medium">Rail {rail.label}
            <span className="ml-2 text-xs font-normal text-ink-muted">net {rail.net} · {rail.kind}</span></div>
          <BudgetBar rail={rail} />
        </div>
        {rail.consumers.length > 0 && (
          <ul className="ml-3 space-y-1.5 border-l-2 border-sand pl-3">
            {rail.consumers.map((c) => <Consumer key={c.ref + c.pin} c={c} selected={c.ref === selected} onSelect={onSelect} />)}
          </ul>
        )}
        {children}
      </div>
    );
  }
  const title = node.type === "external" ? node.label
    : node.type === "supply" ? `${node.ref} · ${node.name}` : `${node.ref} · ${node.name}${node.onboard ? " (onboard regulator)" : ""}`;
  const kind = node.type === "supply" ? `Supply${node.kind ? ` (${node.kind})` : ""}` : node.type === "external" ? "Supply" : "Regulator";
  return (
    <div>
      <div className={`rounded-lg border p-2.5 ${node.bypassed ? "border-warn bg-warn-tint" : "border-sand bg-surface"}`}>
        <div className="text-xs uppercase tracking-wide text-ink-muted">{kind}</div>
        <div className="font-medium">{title}</div>
        {node.type === "supply" && (
          <div className="text-xs">
            <span className={node.volts == null ? "font-medium text-unknown" : "nums"}>{node.volts_label}</span>
            {node.volts_max != null && <span className="nums"> · max {node.volts_max} V</span>}
            {node.volts_max_unknown && node.volts != null && <span className="ml-1 text-unknown">({node.volts_max_unknown})</span>}
          </div>
        )}
        {node.note && <p className="text-xs text-ink">{node.note}</p>}
      </div>
      {children}
    </div>
  );
}

export default function PowerView({ power, selected, onSelect }: {
  power: PowerTree; selected: string | null; onSelect: (ref: string) => void;
}) {
  const rails = new Map(power.rails.map((r) => [r.id, r]));
  return (
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_320px]">
      <section aria-label="Power tree" className="space-y-3">
        {power.tree.length === 0 && <p className="text-sm text-ink-muted">No power connections in this design.</p>}
        <ul className="space-y-4">
          {power.tree.map((n) => <li key={n.id}><TreeNode node={n} rails={rails} selected={selected} onSelect={onSelect} /></li>)}
        </ul>
        <p className="text-xs text-ink-muted">
          Currents and limits come from catalogue specs (field and datasheet page shown); a missing value is UNKNOWN, never
          estimated. Loads on a regulator's rails are counted again on its input. Supply checks are rule R01's own results.
        </p>
      </section>

      <aside className="space-y-3 text-sm">
        {power.flags.map((f) => (
          <div key={f.message} className={`rounded-lg border p-3 ${f.status === "FAIL" ? "border-fail/40 bg-fail-tint" : f.status === "WARN" ? "border-warn/40 bg-warn-tint" : "border-unknown/30 bg-unknown-tint"}`}>
            <StatusBadge status={f.status} label={`Supply into a regulated pin: ${f.status}`} />
            <p className="mt-1.5 text-ink">{f.message}</p>
            {f.fix && <p className="mt-1 text-xs text-ink">Fix: {f.fix}</p>}
          </div>
        ))}

        <div className="card p-3">
          <h3 className="mb-1.5 font-medium">Power budget (R09)</h3>
          {power.r09.length === 0 ? <p className="text-xs text-ink-muted">R09 did not run.</p> : (
            <ul className="space-y-1.5 text-xs">
              {power.r09.map((c, i) => (
                <li key={i}><StatusBadge status={c.status} label={`${shortRule(c.rule_id)} ${c.status}`} /><span className="mt-0.5 block">{c.message}</span></li>
              ))}
            </ul>
          )}
        </div>

        <div className="card p-3">
          <h3 className="mb-1.5 font-medium">Battery life</h3>
          {power.battery_life.length === 0 ? <p className="text-xs text-ink-muted">No battery in this design.</p> : (
            <ul className="space-y-1.5 text-xs">
              {power.battery_life.map((b) => (
                <li key={b.ref}>
                  <span className="font-medium">{b.ref} {b.name}: </span>
                  {b.possible ? <span className="nums">{b.formula}</span> : <span className="text-unknown">{b.message}</span>}
                </li>
              ))}
            </ul>
          )}
        </div>

        <div className="card p-3">
          <h3 className="mb-1.5 font-medium">Review items</h3>
          {power.review.length === 0 ? <p className="text-xs text-ink-muted">Nothing to review in the power checks.</p> : (
            <ul className="space-y-2 text-xs">
              {power.review.map((r, i) => (
                <li key={i}>
                  <StatusBadge status={r.status} label={`${shortRule(r.rule_id)} ${r.status}`} />
                  <span className="mt-0.5 block">{r.message}</span>
                  {r.fix && <span className="block text-ink-muted">Fix: {r.fix}</span>}
                </li>
              ))}
            </ul>
          )}
        </div>
      </aside>
    </div>
  );
}
