/** Shared bits of the architecture views: signal-type line styles, voltage-domain styles, rule badges. */
import type { RuleBadge, SignalKind, VoltageDomain } from "../../types";
import { StatusBadge } from "../StatusBadge";

/** Line style per signal type. Every edge also carries a text label, so colour is never the only cue. */
export const SIGNAL_STYLE: Record<SignalKind, { stroke: string; width: number; dash?: string; text: string }> = {
  digital: { stroke: "var(--color-brand)", width: 1.75, text: "digital" },
  analog: { stroke: "var(--color-brand)", width: 1.75, dash: "7 4", text: "analog" },
  PWM: { stroke: "var(--color-copper)", width: 2, text: "PWM" },
  I2C: { stroke: "var(--color-ink)", width: 2, text: "I2C" },
  "1-Wire": { stroke: "var(--color-ink)", width: 1.75, dash: "2 3", text: "1-Wire" },
  UART: { stroke: "var(--color-copper)", width: 1.75, dash: "7 4", text: "UART" },
  power: { stroke: "var(--color-ink)", width: 3.5, text: "power" },
  ground: { stroke: "var(--color-ink-muted)", width: 1.5, dash: "4 3", text: "ground" },
  switched: { stroke: "var(--color-copper)", width: 2.75, text: "switched load" },
  direct: { stroke: "var(--color-ink-muted)", width: 1.5, text: "direct wire" },
  unresolved: { stroke: "var(--color-warn)", width: 1.75, dash: "5 4", text: "unresolved" },
};

/** Border colour per voltage domain; the domain is always also written as a text tag on the node. */
export const DOMAIN_BORDER: Record<VoltageDomain["key"], string> = {
  "5v": "var(--color-copper)",
  "3v3": "var(--color-brand)",
  battery: "var(--color-ink)",
  other: "var(--color-ink)",
  unknown: "var(--color-sand-strong)",
};

export const shortRule = (id: string) => id.split("_")[0];

export function RuleBadges({ items }: { items: RuleBadge[] }) {
  return (
    <span className="flex flex-wrap gap-1">
      {items.map((b) => (
        <span key={`${b.rule_id}${b.status}`} title={b.message}>
          <StatusBadge status={b.status} label={`${shortRule(b.rule_id)} ${b.status}`} />
        </span>
      ))}
    </span>
  );
}

/** A line sample for legends. */
export function LineSample({ kind }: { kind: SignalKind }) {
  const s = SIGNAL_STYLE[kind];
  return (
    <svg width="28" height="8" aria-hidden="true" className="shrink-0">
      <line x1="1" y1="4" x2="27" y2="4" stroke={s.stroke} strokeWidth={Math.min(s.width, 3.5)} strokeDasharray={s.dash} />
    </svg>
  );
}

export function sourceText(src: { source_file: string | null; source_page: number | null } | null | undefined): string | null {
  if (!src || !src.source_file) return null;
  return src.source_page ? `${src.source_file} p.${src.source_page}` : src.source_file;
}
