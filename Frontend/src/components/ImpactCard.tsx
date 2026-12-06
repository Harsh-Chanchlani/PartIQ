import { label } from "../format";
import type { ChangeImpact } from "../types";

const requirementName = (path: string) => label(path.replace(/^(decomposition|parameters)\./, ""));

function requestedText(impact: ChangeImpact): string {
  const { kind, target, value } = impact.requested;
  const parts = [label(kind)];
  if (target && kind !== "replace_controller") parts.push(target);
  if (value !== null && value !== undefined) parts.push(`→ ${typeof value === "boolean" ? (value ? "on" : "off") : String(value)}`);
  return parts.join(" ");
}

/** Compact summary of what one chat change did to the design. */
export default function ImpactCard({ impact }: { impact: ChangeImpact }) {
  return (
    <div className="mt-2 space-y-2 rounded-md border border-slate-200 bg-white p-3 text-xs text-slate-700">
      <div><span className="font-medium text-slate-900">Change:</span> {requestedText(impact)}</div>
      {impact.changed_requirements.length > 0 && (
        <div><span className="text-slate-500">Requirements:</span> {impact.changed_requirements.map(requirementName).join(", ")}</div>
      )}
      {impact.changed_components.length > 0 && (
        <ul className="space-y-0.5">
          {impact.changed_components.map((c) => (
            <li key={c.role} className="font-mono">
              <span className="font-sans text-slate-500">{label(c.role)}:</span>{" "}
              <span className={c.old ? "text-red-700 line-through" : "text-slate-400"}>{c.old ?? "—"}</span>
              {" → "}
              <span className={c.new ? "text-emerald-700" : "text-slate-400"}>{c.new ?? "removed"}</span>
            </li>
          ))}
        </ul>
      )}
      <div className="flex flex-wrap gap-1">
        {impact.rebuilt_artifacts.map((a) => (
          <span key={a} className="rounded bg-amber-100 px-1.5 py-0.5 text-amber-900" title="rebuilt">{label(a)}</span>
        ))}
        {impact.reused_artifacts.map((a) => (
          <span key={a} className="rounded bg-slate-100 px-1.5 py-0.5 text-slate-500" title="reused (inputs unchanged)">{label(a)}</span>
        ))}
      </div>
      <p className="text-[11px] text-slate-400">
        <span className="mr-1 inline-block h-2 w-2 rounded-sm bg-amber-300" />rebuilt
        <span className="ml-3 mr-1 inline-block h-2 w-2 rounded-sm bg-slate-200" />reused, inputs unchanged
      </p>
      {impact.new_failures.length > 0 && (
        <ul className="list-disc space-y-0.5 pl-4 text-red-700">
          {impact.new_failures.map((c, i) => <li key={i}>New FAIL: {c.message}{c.fix ? ` (fix: ${c.fix})` : ""}</li>)}
        </ul>
      )}
      {impact.new_warnings.length > 0 && (
        <ul className="list-disc space-y-0.5 pl-4 text-amber-700">
          {impact.new_warnings.map((c, i) => <li key={i}>New warning: {c.message}</li>)}
        </ul>
      )}
      {impact.new_failures.length === 0 && impact.new_warnings.length === 0 && (
        <p className="text-emerald-700">No new warnings or failures.</p>
      )}
    </div>
  );
}
