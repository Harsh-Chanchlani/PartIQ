import type { Spec } from "./types";

export const inr = (n: number | null | undefined) =>
  n == null ? "—" : `₹${n.toLocaleString("en-IN", { maximumFractionDigits: 2 })}`;

export function specText(spec: Spec): string {
  const v = spec.value;
  const value = Array.isArray(v) ? v.join(", ") : typeof v === "boolean" ? (v ? "yes" : "no") : String(v);
  return spec.unit ? `${value} ${spec.unit}` : value;
}

export const label = (slug: string) => slug.replace(/_/g, " ");

export type NetKind = "power" | "ground" | "signal";

/** Colour class for a net: red power rails, black ground, blue for everything else. */
export function netKind(net: string): NetKind {
  if (/GND/.test(net)) return "ground";
  if (/^(VCC|VIN|VBAT|PWR)|_POS$/.test(net)) return "power"; // ECHO_5V is a 5 V signal, not a rail
  return "signal";
}

export const NET_COLOUR: Record<NetKind, string> = { power: "#dc2626", ground: "#111827", signal: "#2563eb" };
