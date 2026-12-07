import { Highlight, themes } from "prism-react-renderer";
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
    <button onClick={copy} className="rounded-md border border-slate-300 bg-white px-3 py-1 text-sm hover:bg-slate-50">
      {state === "copied" ? "Copied" : state === "failed" ? "Copy failed" : label}
    </button>
  );
}

function NoFirmware({ result }: { result: GenerateResponse }) {
  return (
    <div className="space-y-4">
      <section className="rounded-lg border border-violet-200 bg-violet-50 p-4 text-sm text-violet-900">
        <h2 className="mb-1 font-medium">No firmware for this design</h2>
        <p>{result.firmware_note ?? "Firmware is only generated for verified template projects."}</p>
        <p className="mt-2 text-violet-800">Use the Wiring tab's pin map to write the sketch yourself.</p>
      </section>
      <section className="rounded-lg border border-slate-200 bg-white p-4 text-sm text-slate-700">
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
              className="rounded-md bg-slate-800 px-3 py-1 text-sm text-white hover:bg-slate-700 disabled:opacity-50">
              {zipping ? "Preparing…" : "Download ZIP"}
            </button>
          </div>
        </div>
        {error && <div className="mb-2"><ErrorBox message={error} onRetry={downloadZip} /></div>}
        <Highlight code={sketch.trimEnd()} language="cpp" theme={themes.github}>
          {({ style, tokens, getLineProps, getTokenProps }) => (
            <pre className="max-h-[520px] overflow-auto rounded-lg border border-slate-200 p-3 text-xs leading-5" style={style}>
              {tokens.map((line, i) => (
                <div key={i} {...getLineProps({ line })}>
                  <span className="mr-4 inline-block w-8 select-none text-right text-slate-400">{i + 1}</span>
                  {line.map((token, j) => <span key={j} {...getTokenProps({ token })} />)}
                </div>
              ))}
            </pre>
          )}
        </Highlight>
      </section>

      <section className="rounded-lg border border-slate-200 bg-white p-4">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="font-medium">Try it in Wokwi</h2>
          <CopyButton text={diagram} label="Copy diagram.json" />
        </div>
        <ol className="mb-3 list-decimal space-y-1 pl-5 text-sm text-slate-700">
          <li>
            Open a new{" "}
            <a className="text-blue-700 underline" target="_blank" rel="noreferrer"
              href={`https://wokwi.com/projects/new/${uno ? "arduino-uno" : "esp32"}`}>
              {uno ? "Arduino Uno" : "ESP32"} project on wokwi.com
            </a>.
          </li>
          <li>Replace the contents of <code>sketch.ino</code> with the code above.</li>
          <li>Open the <code>diagram.json</code> tab, paste the copied diagram, then press the green play button.</li>
        </ol>
        {result.simulation_notes.length > 0 && (
          <div className="rounded-md bg-slate-50 p-3">
            <h3 className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-500">Simulation notes</h3>
            <ul className="list-disc space-y-1 pl-4 text-sm text-slate-700">
              {result.simulation_notes.map((n) => <li key={n}>{n}</li>)}
            </ul>
          </div>
        )}
      </section>
    </div>
  );
}
