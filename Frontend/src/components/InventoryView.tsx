import { useMemo, useState } from "react";
import { generate, suggestFromInventory } from "../api";
import { inr, label } from "../format";
import type { Component, GenerateResponse, ProjectSuggestion } from "../types";
import ErrorBox from "./ErrorBox";

interface Props {
  catalogue: Component[];
  catalogueError: string | null;
  onRetryCatalogue: () => void;
  onResult: (result: GenerateResponse) => void;
}

function SuggestionCard({ s, onBuild, building, error }: {
  s: ProjectSuggestion; onBuild: () => void; building: boolean; error: string | null;
}) {
  return (
    <article className="rounded-xl border border-sand bg-surface p-4">
      <header className="mb-2 flex items-center justify-between gap-2">
        <h3 className="font-medium">{s.name}</h3>
        <span className={`rounded-full px-2 py-0.5 text-xs ${s.can_build ? "bg-pass-tint text-pass" : "bg-sand-soft text-ink-muted"}`}>
          {s.can_build ? "You have everything" : `${s.missing_roles.length} part${s.missing_roles.length > 1 ? "s" : ""} missing`}
        </span>
      </header>
      {s.covered_roles.length > 0 && (
        <p className="mb-2 text-xs text-ink-muted">Covered: {s.covered_roles.map((c) => label(c.role)).join(", ")}</p>
      )}
      {s.missing_roles.length > 0 && (
        <ul className="mb-2 space-y-0.5 text-sm">
          {s.missing_roles.map((m) => (
            <li key={m.role} className="flex justify-between gap-2">
              <span><span className="text-ink-muted">{label(m.role)}:</span> {m.cheapest_option_name}</span>
              <span className="text-ink-muted">{m.price_inr == null ? "price unknown" : inr(m.price_inr)}</span>
            </li>
          ))}
        </ul>
      )}
      <div className="mt-3 flex items-center justify-between">
        <span className="text-sm">
          Extra cost: <span className="font-medium">{s.missing_roles.length === 0 ? inr(0) : inr(s.extra_cost_inr)}</span>
          {s.extra_cost_partial && <span className="text-xs text-ink-muted"> (partial: some prices unknown)</span>}
        </span>
        <button onClick={onBuild} disabled={building}
          className="rounded-lg bg-brand px-3 py-1 text-sm text-white hover:bg-brand-hover disabled:bg-disabled disabled:text-ink-muted disabled:border-transparent">
          {building ? "Generating…" : "Build this"}
        </button>
      </div>
      {error && <div className="mt-2"><ErrorBox message={error} onRetry={onBuild} /></div>}
    </article>
  );
}

export default function InventoryView({ catalogue, catalogueError, onRetryCatalogue, onResult }: Props) {
  const [owned, setOwned] = useState<Set<string>>(new Set());
  const [suggestions, setSuggestions] = useState<ProjectSuggestion[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [building, setBuilding] = useState<string | null>(null);
  const [buildError, setBuildError] = useState<{ type: string; message: string } | null>(null);
  const [built, setBuilt] = useState<string | null>(null);

  const groups = useMemo(() => {
    const map = new Map<string, Component[]>();
    catalogue.forEach((c) => {
      const key = c.category_label ?? label(c.category);
      map.set(key, [...(map.get(key) ?? []), c]);
    });
    return [...map.entries()];
  }, [catalogue]);

  const toggle = (id: string) => setOwned((prev) => {
    const next = new Set(prev);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  async function suggest() {
    setLoading(true);
    setError(null);
    try {
      setSuggestions(await suggestFromInventory([...owned]));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }

  async function build(s: ProjectSuggestion) {
    setBuilding(s.project_type);
    setBuildError(null);
    setBuilt(null);
    try {
      onResult(await generate(s.requirements));
      setBuilt(s.name);
    } catch (e) {
      setBuildError({ type: s.project_type, message: (e as Error).message });
    } finally {
      setBuilding(null);
    }
  }

  if (catalogueError) return <div className="p-4"><ErrorBox message={catalogueError} onRetry={onRetryCatalogue} /></div>;
  if (catalogue.length === 0) return <p className="p-4 text-sm text-ink-muted">Loading parts…</p>;

  return (
    <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4">
      <p className="text-sm text-ink-muted">Tick the parts you already own.</p>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {groups.map(([group, items]) => (
          <fieldset key={group} className="rounded-lg border border-sand p-2">
            <legend className="px-1 text-xs font-medium uppercase tracking-wide text-ink-muted">{group}</legend>
            {items.map((c) => (
              <label key={c.id} className="flex cursor-pointer items-center gap-2 py-0.5 text-sm">
                <input type="checkbox" checked={owned.has(c.id)} onChange={() => toggle(c.id)} className="accent-brand" />
                {c.name}
              </label>
            ))}
          </fieldset>
        ))}
      </div>
      <button onClick={suggest} disabled={loading}
        className="w-full rounded-lg bg-brand py-2 text-sm font-medium text-white hover:bg-brand-hover disabled:bg-disabled disabled:text-ink-muted disabled:border-transparent">
        {loading ? "Checking…" : `What can I build?${owned.size ? ` (${owned.size} parts)` : ""}`}
      </button>
      {error && <ErrorBox message={error} onRetry={suggest} />}
      {built && <p className="text-sm text-pass">Generated “{built}”. See the tabs on the right.</p>}
      {suggestions && (
        <div className="space-y-3">
          {suggestions.map((s) => (
            <SuggestionCard key={s.project_type} s={s} onBuild={() => void build(s)}
              building={building === s.project_type}
              error={buildError?.type === s.project_type ? buildError.message : null} />
          ))}
          <p className="text-xs text-ink-muted">
            Generation picks the recommended catalogue part for each role, which may differ from the one you own in the same category.
          </p>
        </div>
      )}
    </div>
  );
}
