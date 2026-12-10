import { Highlight, type PrismTheme } from "prism-react-renderer";

/** Firmware on ink (index.css tokens): every token colour keeps ≥ 4.5:1 on the ink background. */
const INK_THEME: PrismTheme = {
  plain: { color: "var(--color-sidebar-text)", backgroundColor: "var(--color-ink)" },
  styles: [
    { types: ["comment", "prolog", "doctype", "cdata"], style: { color: "var(--color-sidebar-muted)", fontStyle: "italic" } },
    { types: ["keyword", "builtin", "important", "atrule"], style: { color: "var(--color-copper-400)" } },
    { types: ["string", "char", "attr-value"], style: { color: "var(--color-brand-tint)" } },
    { types: ["number", "boolean", "constant"], style: { color: "var(--color-copper-tint)" } },
    { types: ["function", "class-name", "macro", "directive"], style: { color: "var(--color-sidebar-text)", fontWeight: "600" } },
    { types: ["punctuation", "operator"], style: { color: "var(--color-sidebar-muted)" } },
  ],
};
import { useState } from "react";
import { exportFirmwareZip, saveBlob } from "../api";
import type { GenerateResponse } from "../types";
import ErrorBox from "./ErrorBox";

function CopyButton({ text, label }: { text: string; label: string }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  async function copy() {
    try {
      await navigator.clipboard.writeText(text);
      setState("copied");
    } catch {
      setState("failed");
    }
    setTimeout(() => setState("idle"), 1500);
  }
  return (
    <button onClick={copy} className="rounded-lg border border-sand-strong bg-surface px-3 py-1 text-sm hover:bg-bg">
      {state === "copied" ? "Copied" : state === "failed" ? "Copy failed" : label}
    </button>
  );
}

function NoFirmware({ result }: { result: GenerateResponse }) {
  return (
    <div className="space-y-4">
      <section className="card p-4 text-sm text-ink">
        <h2 className="mb-1 font-medium">No firmware for this design</h2>
        <p>{result.firmware_note ?? "Firmware is only generated for verified template projects."}</p>
        <p className="mt-2 text-ink-muted">Use the Wiring tab's pin map to write the sketch yourself.</p>
      </section>
      <section className="rounded-xl border border-sand bg-surface p-4 text-sm text-ink">
        <h2 className="mb-1 font-medium">Wokwi</h2>
        {result.simulation_notes.length > 0
          ? <ul className="list-disc space-y-1 pl-4">{result.simulation_notes.map((n) => <li key={n}>{n}</li>)}</ul>
          : <p>No Wokwi diagram for this design.</p>}
      </section>
    </div>
  );
}

export default function CodeTab({ result }: { result: GenerateResponse }) {
  if (result.mode === "dynamic" || !result.firmware["sketch.ino"]) return <NoFirmware result={result} />;
  return <TemplateCode result={result} />;
}

function TemplateCode({ result }: { result: GenerateResponse }) {
  const [error, setError] = useState<string | null>(null);
  const [zipping, setZipping] = useState(false);
  const sketch = result.firmware["sketch.ino"] ?? "";
  const diagram = JSON.stringify(result.wokwi_diagram, null, 2);
  const parts = (result.wokwi_diagram.parts as { type?: string }[] | undefined) ?? [];
  const uno = parts[0]?.type === "wokwi-arduino-uno";
  const project = result.project_type ?? "project";

  async function downloadZip() {
    if (!result.project_type) return;
    setZipping(true);
    setError(null);
    try {
      saveBlob(await exportFirmwareZip(result.project_type, result.firmware, result.wokwi_diagram), `${project}.zip`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setZipping(false);
    }
  }

  return (
    <div className="space-y-5">
      <section>
        <div className="mb-2 flex items-center justify-between">
          <h2 className="font-mono text-sm font-medium">{project}.ino</h2>
          <div className="flex gap-2">
            <CopyButton text={sketch} label="Copy" />
            <button onClick={downloadZip} disabled={zipping || !result.project_type}
              className="rounded-lg bg-brand px-3 py-1 text-sm text-white hover:bg-brand-hover disabled:bg-disabled disabled:text-ink-muted disabled:border-transparent">
              {zipping ? "Preparing…" : "Download ZIP"}
            </button>
          </div>
        </div>
        {error && <div className="mb-2"><ErrorBox message={error} onRetry={downloadZip} /></div>}
        <Highlight code={sketch.trimEnd()} language="cpp" theme={INK_THEME}>
          {({ style, tokens, getLineProps, getTokenProps }) => (
            <pre className="code-block max-h-[520px] overflow-auto p-3 text-xs leading-5" style={style}>
              {tokens.map((line, i) => (
                <div key={i} {...getLineProps({ line })}>
                  <span className="mr-4 inline-block w-8 select-none text-right text-ink-muted">{i + 1}</span>
                  {line.map((token, j) => <span key={j} {...getTokenProps({ token })} />)}
                </div>
              ))}
            </pre>
          )}
        </Highlight>
      </section>

      <section className="rounded-xl border border-sand bg-surface p-4">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="font-medium">Try it in Wokwi</h2>
          <CopyButton text={diagram} label="Copy diagram.json" />
        </div>
        <ol className="mb-3 list-decimal space-y-1 pl-5 text-sm text-ink">
          <li>
            Open a new{" "}
            <a className="text-brand underline" target="_blank" rel="noreferrer"
              href={`https://wokwi.com/projects/new/${uno ? "arduino-uno" : "esp32"}`}>
              {uno ? "Arduino Uno" : "ESP32"} project on wokwi.com
            </a>.
          </li>
          <li>Replace the contents of <code>sketch.ino</code> with the code above.</li>
          <li>Open the <code>diagram.json</code> tab, paste the copied diagram, then press the green play button.</li>
        </ol>
        {result.simulation_notes.length > 0 && (
          <div className="rounded-lg bg-bg p-3">
            <h3 className="mb-1 text-xs font-medium uppercase tracking-wide text-ink-muted">Simulation notes</h3>
            <ul className="list-disc space-y-1 pl-4 text-sm text-ink">
              {result.simulation_notes.map((n) => <li key={n}>{n}</li>)}
            </ul>
          </div>
        )}
      </section>
    </div>
  );
}
