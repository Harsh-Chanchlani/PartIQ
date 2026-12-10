import { label } from "../format";
import type { ChangeImpact } from "../types";

const requirementName = (path: string) => label(path.replace(/^(decomposition|parameters|plan)\./, ""));

/** Readable artifact names (the raw ids read badly next to each other, e.g. "pin map wokwi"). */
const ARTIFACT_NAMES: Record<string, string> = {
  requirements: "Requirements", design: "Design", parts: "Parts", pin_map: "Pin map", circuit: "Wiring",
  checks: "Checks", bom: "BOM", wokwi: "Wokwi diagram", firmware: "Firmware", explanation: "Explanation",
};
const artifactName = (a: string) => ARTIFACT_NAMES[a] ?? label(a);

function requestedText(impact: ChangeImpact): string {
  if (impact.summary) return impact.summary;
  if (!impact.requested) return "Design updated";
  const { kind, target, value } = impact.requested;
  const parts = [label(kind)];
  if (target && kind !== "replace_controller") parts.push(target);
  if (value !== null && value !== undefined) parts.push(`→ ${typeof value === "boolean" ? (value ? "on" : "off") : String(value)}`);
  return parts.join(" ");
}

/** Compact summary of what one chat change did to the design. */
export default function ImpactCard({ impact }: { impact: ChangeImpact }) {
  return (
    <div className="mt-2 space-y-2 rounded-lg border border-sand bg-surface p-3 text-xs text-ink">
      <div><span className="font-medium text-ink">Change:</span> {requestedText(impact)}</div>
      {impact.changed_requirements.length > 0 && (
        <div><span className="text-ink-muted">Requirements:</span> {impact.changed_requirements.map(requirementName).join(", ")}</div>
      )}
      {impact.changed_components.length > 0 && (
        <ul className="space-y-0.5">
          {impact.changed_components.map((c) => (
            <li key={c.role} className="font-mono">
              <span className="font-sans text-ink-muted">{label(c.role)}:</span>{" "}
              <span className={c.old ? "text-fail line-through" : "text-ink-muted"}>{c.old ?? "—"}</span>
              {" → "}
              <span className={c.new ? "text-pass" : "text-ink-muted"}>{c.new ?? "removed"}</span>
            </li>
          ))}
        </ul>
      )}
      <dl className="grid grid-cols-[auto_1fr] items-start gap-x-2 gap-y-1">
        <dt className="pt-0.5 text-ink-muted">Rebuilt:</dt>
        <dd className="flex flex-wrap gap-1">
          {impact.rebuilt_artifacts.length === 0 && <span className="text-ink-muted">nothing</span>}
          {impact.rebuilt_artifacts.map((a) => (
            <span key={a} className="rounded bg-warn-tint px-1.5 py-0.5 text-warn">{artifactName(a)}</span>
          ))}
        </dd>
        <dt className="pt-0.5 text-ink-muted" title="inputs unchanged, so the previous result was kept">Reused:</dt>
        <dd className="flex flex-wrap gap-1">
          {impact.reused_artifacts.length === 0 && <span className="text-ink-muted">nothing</span>}
          {impact.reused_artifacts.map((a) => (
            <span key={a} className="rounded bg-sand-soft px-1.5 py-0.5 text-ink-muted">{artifactName(a)}</span>
          ))}
        </dd>
      </dl>
      {impact.new_failures.length > 0 && (
        <ul className="list-disc space-y-0.5 pl-4 text-fail">
          {impact.new_failures.map((c, i) => <li key={i}>New FAIL: {c.message}{c.fix ? ` (fix: ${c.fix})` : ""}</li>)}
        </ul>
      )}
      {impact.new_warnings.length > 0 && (
        <ul className="list-disc space-y-0.5 pl-4 text-warn">
          {impact.new_warnings.map((c, i) => <li key={i}>New warning: {c.message}</li>)}
        </ul>
      )}
      {impact.new_failures.length === 0 && impact.new_warnings.length === 0 && (
        <p className="text-pass">No new warnings or failures.</p>
      )}
    </div>
  );
}
