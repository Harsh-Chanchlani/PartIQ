import { useEffect, useState } from "react";
import { getAIHealth, getComponents } from "./api";
import Chat from "./components/Chat";
import ChecksTab from "./components/ChecksTab";
import CodeTab from "./components/CodeTab";
import InventoryView from "./components/InventoryView";
import PartsTab from "./components/PartsTab";
import WiringTab from "./components/WiringTab";
import type { AIHealth, Component, GenerateResponse } from "./types";

type Mode = "describe" | "inventory";
type Tab = "parts" | "wiring" | "checks" | "code";
const TABS: { id: Tab; label: string }[] = [
  { id: "parts", label: "Parts & BOM" },
  { id: "wiring", label: "Wiring" },
  { id: "checks", label: "Checks" },
  { id: "code", label: "Code" },
];

function StatusDot() {
  const [health, setHealth] = useState<AIHealth | null>(null);
  const [down, setDown] = useState(false);

  useEffect(() => {
    let alive = true;
    const poll = () =>
      getAIHealth()
        .then((h) => { if (alive) { setHealth(h); setDown(false); } })
        .catch(() => { if (alive) setDown(true); });
    poll();
    const timer = setInterval(poll, 30_000);
    return () => { alive = false; clearInterval(timer); };
  }, []);

  let colour = "bg-slate-300", label = "Checking AI…";
  if (down) { colour = "bg-red-500"; label = "API unreachable"; }
  else if (health?.mode === "mock") { colour = "bg-slate-400"; label = "AI: mock mode"; }
  else if (health?.ok) { colour = "bg-emerald-500"; label = `AI: live (${health.model})`; }
  else if (health) { colour = "bg-red-500"; label = `AI down: ${health.error ?? "unknown error"}`; }

  return (
    <span className="flex items-center gap-2 text-xs text-slate-500" title={label}>
      <span className={`h-2.5 w-2.5 rounded-full ${colour}`} aria-hidden />
      {label}
    </span>
  );
}

export default function App() {
  const [mode, setMode] = useState<Mode>("describe");
  const [tab, setTab] = useState<Tab>("parts");
  const [result, setResult] = useState<GenerateResponse | null>(null);
  const [catalogue, setCatalogue] = useState<Component[]>([]);
  const [catalogueError, setCatalogueError] = useState<string | null>(null);

  const loadCatalogue = () => {
    setCatalogueError(null);
    getComponents().then(setCatalogue).catch((e: Error) => setCatalogueError(e.message));
  };
  useEffect(loadCatalogue, []);

  const showResult = (r: GenerateResponse) => { setResult(r); setTab("parts"); };

  return (
    <div className="flex h-full flex-col">
      <header className="flex items-center justify-between border-b border-slate-200 bg-white px-5 py-3">
        <div className="flex items-center gap-6">
          <h1 className="text-lg font-semibold tracking-tight">ProtoPilot</h1>
          <div className="flex rounded-md border border-slate-200 p-0.5 text-sm" role="tablist">
            {(["describe", "inventory"] as Mode[]).map((m) => (
              <button key={m} role="tab" aria-selected={mode === m} onClick={() => setMode(m)}
                className={`rounded px-3 py-1 ${mode === m ? "bg-slate-800 text-white" : "text-slate-600 hover:bg-slate-100"}`}>
                {m === "describe" ? "Describe an idea" : "Use what I have"}
              </button>
            ))}
          </div>
        </div>
        <StatusDot />
      </header>

      <main className="flex min-h-0 flex-1">
        <section className="flex w-2/5 min-w-0 flex-col border-r border-slate-200 bg-white">
          {/* Chat stays mounted so its history survives switching modes. */}
          <div className={mode === "describe" ? "flex min-h-0 flex-1 flex-col" : "hidden"}>
            <Chat onResult={showResult} />
          </div>
          {mode === "inventory" && (
            <InventoryView catalogue={catalogue} catalogueError={catalogueError}
              onRetryCatalogue={loadCatalogue} onResult={showResult} />
          )}
        </section>

        <section className="flex w-3/5 min-w-0 flex-col">
          <nav className="flex gap-1 border-b border-slate-200 bg-white px-4" role="tablist">
            {TABS.map((t) => (
              <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}
                className={`-mb-px border-b-2 px-3 py-2.5 text-sm ${tab === t.id
                  ? "border-slate-800 font-medium text-slate-900" : "border-transparent text-slate-500 hover:text-slate-800"}`}>
                {t.label}
              </button>
            ))}
          </nav>
          <div className="min-h-0 flex-1 overflow-auto p-5">
            {!result ? (
              <div className="flex h-full items-center justify-center text-sm text-slate-400">
                Describe a project or pick the parts you own to see results here.
              </div>
            ) : tab === "parts" ? <PartsTab result={result} catalogue={catalogue} />
              : tab === "wiring" ? <WiringTab result={result} catalogue={catalogue} />
              : tab === "checks" ? <ChecksTab checks={result.checks} />
              : <CodeTab result={result} />}
          </div>
        </section>
      </main>
    </div>
  );
}
