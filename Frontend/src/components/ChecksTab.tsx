import type { CheckResult, CheckStatus } from "../types";
import { STATUS_STYLE } from "./StatusBadge";

const GROUPS: { status: CheckStatus; title: string }[] = [
  { status: "FAIL", title: "Failed" },
  { status: "WARN", title: "Warnings" },
  { status: "UNKNOWN", title: "Could not check (missing data)" },
  { status: "PASS", title: "Passed" },
];

/** "R01_supply_voltage" → { code: "R01", name: "Supply voltage" } */
function ruleName(ruleId: string): { code: string; name: string } {
  const m = /^(R\d+)_?(.*)$/.exec(ruleId);
  const words = (m ? m[2] : ruleId).replace(/_/g, " ").trim();
  return { code: m ? m[1] : "", name: words ? words[0].toUpperCase() + words.slice(1) : ruleId };
}

/** One message often packs several findings ("…; missing spec: …"): show each on its own line. */
function findings(message: string): string[] {
  return message.split(/;\s+(?=missing spec|[A-Z0-9]+\.|[A-Z][a-z])/).map((s) => s.trim()).filter(Boolean);
}

interface RuleGroup { rule_id: string; components: string[]; lines: string[]; fixes: string[] }

/** Same rule, same status → one entry (e.g. one "unresolved connections" warning per wire becomes one list). */
function groupByRule(items: CheckResult[]): RuleGroup[] {
  const groups = new Map<string, RuleGroup>();
  for (const c of items) {
    const g = groups.get(c.rule_id) ?? { rule_id: c.rule_id, components: [], lines: [], fixes: [] };
    c.components.forEach((x) => { if (!g.components.includes(x)) g.components.push(x); });
    findings(c.message).forEach((l) => { if (!g.lines.includes(l)) g.lines.push(l); });
    if (c.fix && !g.fixes.includes(c.fix)) g.fixes.push(c.fix);
    groups.set(c.rule_id, g);
  }
  return [...groups.values()];
}

export default function ChecksTab({ checks }: { checks: CheckResult[] }) {
  return (
    <div className="space-y-4">
      <div className="rounded-lg border border-warn/40 bg-warn-tint px-4 py-3 text-sm text-warn" role="note">
        Checks are automated and limited. Verify wiring and power ratings before powering on.
      </div>
      {GROUPS.map(({ status, title }) => {
        const items = checks.filter((c) => c.status === status);
        const groups = groupByRule(items);
        return (
          <details key={status} open={status !== "PASS" && items.length > 0} className="card">
            <summary className="flex cursor-pointer items-center gap-3 px-4 py-2.5">
              <span className={`flex h-7 w-7 items-center justify-center rounded-full border ${STATUS_STYLE[status].tint} ${STATUS_STYLE[status].text} ${STATUS_STYLE[status].border}`}>
                {(() => { const Icon = STATUS_STYLE[status].icon; return <Icon size={15} />; })()}
              </span>
              <span className="font-medium">{title}</span>
              <span className="ml-auto rounded-full bg-sand-soft px-2 text-xs text-ink-muted">{items.length}</span>
            </summary>
            {groups.length > 0 && (
              <ul className="divide-y divide-sand border-t border-sand">
                {groups.map((g) => {
                  const { code, name } = ruleName(g.rule_id);
                  return (
                    <li key={g.rule_id} className="space-y-1.5 px-4 py-3 text-sm">
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                        {code && <span className="font-mono text-xs text-ink-muted">{code}</span>}
                        <span className="font-medium">{name}</span>
                        {g.components.map((x) => (
                          <span key={x} className="rounded bg-sand-soft px-1.5 py-0.5 font-mono text-[11px] text-ink-muted">{x}</span>
                        ))}
                      </div>
                      {g.lines.length === 1 ? (
                        <p className="break-words text-ink">{g.lines[0]}</p>
                      ) : (
                        <ul className="list-disc space-y-0.5 pl-5 text-ink">
                          {g.lines.map((l) => <li key={l} className="break-words">{l}</li>)}
                        </ul>
                      )}
                      {g.fixes.map((f) => (
                        <p key={f} className="text-ink-muted"><span className="font-medium">Fix:</span> {f}</p>
                      ))}
                    </li>
                  );
                })}
              </ul>
            )}
          </details>
        );
      })}
    </div>
  );
}
