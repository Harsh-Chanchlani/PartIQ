/** Check-result / state badges: status colours (index.css) ALWAYS with an icon and a text label. */
import type { ReactNode } from "react";
import { CheckCircle, QuestionCircle, Triangle, XOctagon } from "./Icons";

export type Status = "PASS" | "WARN" | "FAIL" | "UNKNOWN";

export const STATUS_STYLE: Record<Status, { tint: string; text: string; border: string; icon: (p: { size?: number }) => ReactNode; label: string }> = {
  PASS: { tint: "bg-pass-tint", text: "text-pass", border: "border-pass/30", icon: CheckCircle, label: "Pass" },
  WARN: { tint: "bg-warn-tint", text: "text-warn", border: "border-warn/30", icon: Triangle, label: "Warning" },
  FAIL: { tint: "bg-fail-tint", text: "text-fail", border: "border-fail/30", icon: XOctagon, label: "Fail" },
  UNKNOWN: { tint: "bg-unknown-tint", text: "text-unknown", border: "border-unknown/30", icon: QuestionCircle, label: "Unknown" },
};

export function StatusBadge({ status, label, solid = false }: { status: Status; label?: string; solid?: boolean }) {
  const s = STATUS_STYLE[status];
  const Icon = s.icon;
  const tone = solid && status === "FAIL" ? "bg-fail text-white border-fail" : `${s.tint} ${s.text} ${s.border}`;
  return (
    <span className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2 py-0.5 text-xs font-medium ${tone}`}>
      <Icon size={13} />
      {label ?? s.label}
    </span>
  );
}

/** Indexing state of a datasheet: Indexed / Processing x% / Failed (reason) / Not indexed, plus "Unreviewed". */
export function IndexBadge({ status, progress, error }: { status: string; progress?: number; error?: string | null }) {
  if (status === "DONE") return <StatusBadge status="PASS" label="Indexed" />;
  if (status === "FAILED") return <span title={error ?? undefined}><StatusBadge status="FAIL" label="Failed" /></span>;
  if (status === "NOT_INDEXED") return <StatusBadge status="UNKNOWN" label="Not indexed" />;
  return <StatusBadge status="WARN" label={`Processing ${progress ?? 0}%`} />;
}
