import type { CheckResult, CheckStatus } from "../types";

const GROUPS: { status: CheckStatus; icon: string; title: string; tone: string }[] = [
  { status: "FAIL", icon: "✕", title: "Failed", tone: "border-red-200 bg-red-50 text-red-800" },
  { status: "WARN", icon: "!", title: "Warnings", tone: "border-amber-200 bg-amber-50 text-amber-800" },
  { status: "UNKNOWN", icon: "?", title: "Could not check (missing data)", tone: "border-slate-200 bg-slate-50 text-slate-700" },
  { status: "PASS", icon: "✓", title: "Passed", tone: "border-emerald-200 bg-emerald-50 text-emerald-800" },
];

export default function ChecksTab({ checks }: { checks: CheckResult[] }) {
  return (
    <div className="space-y-4">
      <div className="rounded-md border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-900" role="note">
        Checks are automated and limited. Verify wiring and power ratings before powering on.
      </div>
      {GROUPS.map(({ status, icon, title, tone }) => {
        const items = checks.filter((c) => c.status === status);
        return (
          <details key={status} open={status !== "PASS" && items.length > 0} className="rounded-lg border border-slate-200 bg-white">
            <summary className="flex cursor-pointer items-center gap-3 px-4 py-2.5">
              <span className={`flex h-6 w-6 items-center justify-center rounded-full border text-xs font-bold ${tone}`} aria-hidden>{icon}</span>
              <span className="font-medium">{title}</span>
              <span className="ml-auto rounded-full bg-slate-100 px-2 text-xs text-slate-600">{items.length}</span>
            </summary>
            {items.length > 0 && (
              <ul className="divide-y divide-slate-100 border-t border-slate-100">
                {items.map((c, i) => (
                  <li key={`${c.rule_id}-${i}`} className="px-4 py-2.5 text-sm">
                    <div className="flex items-baseline justify-between gap-3">
                      <p>{c.message}</p>
                      <span className="shrink-0 font-mono text-xs text-slate-400">{c.rule_id}{c.components.length ? ` · ${c.components.join(", ")}` : ""}</span>
                    </div>
                    {c.fix && <p className="mt-1 text-slate-600"><span className="font-medium">Fix:</span> {c.fix}</p>}
                  </li>
                ))}
              </ul>
            )}
          </details>
        );
      })}
    </div>
  );
}
