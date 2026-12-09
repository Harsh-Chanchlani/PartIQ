import { useEffect, useRef, useState, type ReactNode } from "react";
import { ApiError, cancelRequest, createProject, getProjectMessages, postProjectMessage } from "../api";
import type { MessageOut, NextAction, Outcome, ServedBy, TraceEntry } from "../types";
import { BACKUP_LABELS } from "../types";
import CitationChip from "./Citation";
import ErrorBox from "./ErrorBox";
import ImpactCard from "./ImpactCard";
import Markdown from "./Markdown";

const newRequestId = () =>
  (globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}${Math.random().toString(36).slice(2)}`).replace(/-/g, "");

interface Props {
  projectId: string | null; // null = the next message creates a new project
  readOnly: boolean; // an older version is being viewed
  versionKey: string | null; // current version id: history is reloaded when it changes (e.g. after a restore)
  onCreated: (outcome: Outcome) => void;
  onChanged: (outcome: Outcome) => void;
}

export default function Chat({ projectId, readOnly, versionKey, onCreated, onChanged }: Props) {
  const [messages, setMessages] = useState<MessageOut[]>([]);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [pending, setPending] = useState<string | null>(null); // shown while its request runs or after it failed
  const [failed, setFailed] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [elapsed, setElapsed] = useState(0);
  const running = useRef<{ id: string; abort: AbortController } | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  const loadHistory = (id: string) => {
    setHistoryError(null);
    getProjectMessages(id).then(setMessages).catch((e: Error) => setHistoryError(e.message));
  };

  useEffect(() => {
    setMessages([]);
    setPending(null);
    setFailed(null);
    if (projectId) loadHistory(projectId);
  }, [projectId]);

  useEffect(() => { if (projectId && versionKey) loadHistory(projectId); }, [versionKey]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth" }); }, [messages, loading, failed, notice]);

  useEffect(() => {
    if (!loading) return;
    const start = Date.now();
    setElapsed(0);
    const timer = setInterval(() => setElapsed(Math.round((Date.now() - start) / 1000)), 1000);
    return () => clearInterval(timer);
  }, [loading]);

  async function ask(message: string, newProject = false) {
    const run = { id: newRequestId(), abort: new AbortController() };
    running.current = run;
    setLoading(true);
    setFailed(null);
    setNotice(null);
    setPending(message);
    const stoppable = { requestId: run.id, signal: run.abort.signal };
    try {
      if (projectId && !newProject) {
        const outcome = await postProjectMessage(projectId, message, stoppable);
        setMessages(await getProjectMessages(projectId));
        onChanged(outcome);
      } else {
        onCreated(await createProject(message, stoppable)); // the new id reloads the history from the API
      }
      setPending(null);
    } catch (e) {
      if (running.current !== run) return; // stopped (or superseded): stop() already updated the UI
      setFailed(e instanceof ApiError && e.code === "cancelled" ? null : (e as Error).message);
    } finally {
      if (running.current === run) {
        running.current = null;
        setLoading(false);
      }
    }
  }

  /** Stop button: abort the request and tell the backend to stop at its next step (nothing is saved). */
  function stop() {
    const run = running.current;
    if (!run) return;
    running.current = null;
    run.abort.abort();
    cancelRequest(run.id).catch(() => undefined);
    setLoading(false);
    if (pending) setInput(pending); // give the text back so it can be edited and sent again
    setPending(null);
    setNotice("Stopped. Nothing was saved.");
    if (projectId) setTimeout(() => loadHistory(projectId), 1500);
  }

  function send(text = input) {
    const message = text.trim();
    if (!message || loading) return;
    setInput("");
    void ask(message);
  }

  function act(action: NextAction) {
    if (loading) return;
    void ask(action.message, action.kind === "new_project");
  }

  const empty = messages.length === 0 && !pending;
  // Buttons come only from the backend's next_actions on the latest assistant reply.
  const last = messages[messages.length - 1];
  const actions = last?.role === "assistant" ? last.structured_data?.next_actions ?? [] : [];
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
        {historyError && projectId && <ErrorBox message={historyError} onRetry={() => loadHistory(projectId)} />}
        {empty && !projectId && (
          <div className="space-y-2 text-sm text-slate-500">
            <p>Describe a small low-voltage electronics project in your own words (English or Hinglish is fine).
              I'll plan it, pick parts from the catalogue, wire them, check the circuit and save it as a project you can change by chat.</p>
            <p className="text-xs">Every part and wire is labelled: Verified, AI-proposed, or AI-suggested (check before building).</p>
          </div>
        )}
        {messages.map((m) => <MessageBubble key={m.id} message={m} />)}
        {pending && <Bubble user text={pending} />}
        {loading && (
          <p className="text-sm text-slate-400">
            Working… {elapsed > 0 && `${elapsed} s · `}the live model can take a minute or two. Press Stop to cancel.
          </p>
        )}
        {notice && !loading && <p className="text-sm text-slate-500">{notice}</p>}
        {failed && <ErrorBox message={failed} onRetry={() => pending && void ask(pending)} />}
        {projectId && actions.length > 0 && !loading && !pending && !readOnly && (
          <div className="flex flex-wrap gap-1.5 pt-1">
            {actions.map((a) => (
              <button key={`${a.kind}:${a.label}`} onClick={() => act(a)} title={a.message}
                className={`rounded-full border px-2.5 py-1 text-xs hover:bg-slate-50 ${a.kind === "new_project"
                  ? "border-slate-400 font-medium text-slate-800" : "border-slate-200 text-slate-600"}`}>
                {a.kind === "new_project" ? `+ ${a.label}` : a.label}
              </button>
            ))}
          </div>
        )}
        <div ref={bottom} />
      </div>
      <form className="flex gap-2 border-t border-slate-200 p-3" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <textarea value={input} onChange={(e) => setInput(e.target.value)} rows={2} disabled={loading || readOnly}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }}
          placeholder={readOnly ? "Viewing an older version: go back to the current one to make changes"
            : projectId ? "Ask a question, report a problem or ask for a change" : "e.g. a bird scarer that works on motion and runs on battery"}
          className="flex-1 resize-none rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none disabled:bg-slate-50" />
        {loading ? (
          <button type="button" onClick={stop}
            className="flex items-center gap-1.5 rounded-md border border-red-300 bg-red-50 px-4 text-sm font-medium text-red-700 hover:bg-red-100">
            <span className="inline-block h-2.5 w-2.5 rounded-sm bg-red-600" aria-hidden /> Stop
          </button>
        ) : (
          <button type="submit" disabled={readOnly || !input.trim()}
            className="rounded-md bg-slate-800 px-4 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-40">
            Send
          </button>
        )}
      </form>
    </div>
  );
}

function Bubble({ user, text, tone, children }: { user?: boolean; text: string; tone?: "error" | "question"; children?: ReactNode }) {
  const colour = user ? "bg-slate-800 text-white"
    : tone === "error" ? "bg-red-50 text-red-800 border border-red-200"
    : tone === "question" ? "bg-amber-50 text-amber-900 border border-amber-200"
    : "bg-slate-100 text-slate-800";
  return (
    <div className={`flex ${user ? "justify-end" : "justify-start"}`}>
      <div className={`max-w-[90%] rounded-lg px-3 py-2 text-sm ${colour}`}>
        {user ? <span className="whitespace-pre-wrap">{text}</span> : <Markdown text={text} />}
        {children}
      </div>
    </div>
  );
}

function MessageBubble({ message }: { message: MessageOut }) {
  if (message.role === "user") return <Bubble user text={message.content} />;
  const data = message.structured_data;
  const tone = data?.status === "FAILED" ? "error" : data?.status === "NEEDS_CLARIFICATION" ? "question" : undefined;
  return (
    <Bubble text={message.content} tone={tone}>
      {data?.impact && <ImpactCard impact={data.impact} />}
      {data?.trace && data.trace.length > 0 && <HowIDecided trace={data.trace} />}
      {data?.served_by && <ServedByBadge served={data.served_by} />}
    </Bubble>
  );
}

/** Which model wrote this reply: the HPC Qwen (primary) or the backup (NVIDIA / Grok / Groq). */
function ServedByBadge({ served }: { served: ServedBy }) {
  const backup = served.provider !== "primary" && served.provider !== "mock";
  const name = BACKUP_LABELS[served.provider] ?? served.provider;
  const label = backup ? `Backup: ${name} ${served.model.replace(/^models\//, "")}`
    : served.provider === "primary" ? `HPC ${served.model}` : "Mock replies";
  const mixed = served.calls && Object.keys(served.calls).length > 1;
  const title = mixed
    ? `LLM calls this turn: ${Object.entries(served.calls!).map(([p, n]) => `${p === "primary" ? "HPC" : p} ${n}`).join(", ")}`
    : backup ? `The HPC model was unavailable, so the ${name} backup answered` : undefined;
  return (
    <div className="mt-1.5">
      <span title={title} className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${backup
        ? "bg-amber-100 text-amber-900" : "bg-slate-200/70 text-slate-500"}`}>{label}{mixed ? " (mixed)" : ""}</span>
    </div>
  );
}

const STEP_NAMES: Record<string, string> = {
  plan: "Understanding the request", parts: "Choosing parts", revise_parts: "Fixing rule failures",
  revise_plan: "Applying the change", answer: "Answering", improve: "Reviewing the design",
};
const TOOL_TAG: Record<string, string> = { get_part: "catalogue", search_parts: "search", ask_datasheet: "datasheet" };

/** The lookups the AI made for this reply (catalogue records, datasheet pages), with links to the cited pages. */
function HowIDecided({ trace }: { trace: TraceEntry[] }) {
  const shown = trace.filter((t) => !t.cached);
  const steps = [...new Set(shown.map((t) => t.step))];
  return (
    <details className="mt-2 rounded-md border border-slate-200 bg-white text-xs text-slate-700">
      <summary className="cursor-pointer px-3 py-1.5 font-medium text-slate-600">How I decided ({shown.length} lookup{shown.length === 1 ? "" : "s"})</summary>
      <div className="space-y-2 border-t border-slate-100 px-3 py-2">
        {steps.map((step) => (
          <div key={step}>
            <div className="mb-1 text-[11px] uppercase tracking-wide text-slate-400">{STEP_NAMES[step] ?? step.replace(/_/g, " ")}</div>
            <ul className="space-y-1">
              {shown.filter((t) => t.step === step).map((t, i) => (
                <li key={i} className={`flex gap-1.5 ${t.error ? "text-slate-400" : ""}`}>
                  <span className="mt-px h-fit shrink-0 rounded bg-slate-100 px-1 text-[10px] uppercase text-slate-500">{TOOL_TAG[t.tool] ?? t.tool}</span>
                  <span className="min-w-0 flex-1 break-words">
                    {t.summary}
                    {t.citations.length > 0 && (
                      <span className="ml-1 inline-flex flex-wrap gap-1 align-middle">
                        {t.citations.map((c) => <CitationChip key={`${c.file}:${c.page}`} citation={c} />)}
                      </span>
                    )}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </details>
  );
}
