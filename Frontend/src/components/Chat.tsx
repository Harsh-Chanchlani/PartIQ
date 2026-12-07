import { useEffect, useRef, useState, type ReactNode } from "react";
import { createProject, getProjectMessages, postProjectMessage } from "../api";
import type { MessageOut, Outcome } from "../types";
import ErrorBox from "./ErrorBox";
import ImpactCard from "./ImpactCard";

interface Props {
  projectId: string | null; // null = the next message creates a new project
  readOnly: boolean; // an older version is being viewed
  versionKey: string | null; // current version id: history is reloaded when it changes (e.g. after a restore)
  onCreated: (outcome: Outcome) => void;
  onChanged: (outcome: Outcome) => void;
}

const EXAMPLES = [
  "Water my balcony plant automatically when the soil is dry, with Wi-Fi.",
  "Monitor my plant: soil moisture, temperature, humidity and light level over Wi-Fi.",
  "Turn on a light when someone walks past at night.",
];
const FOLLOW_UPS = ["Use an Arduino Uno instead", "Remove Wi-Fi", "Add a light sensor"];

export default function Chat({ projectId, readOnly, versionKey, onCreated, onChanged }: Props) {
  const [messages, setMessages] = useState<MessageOut[]>([]);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [pending, setPending] = useState<string | null>(null); // shown while its request runs or after it failed
  const [failed, setFailed] = useState<string | null>(null);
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

  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth" }); }, [messages, loading, failed]);

  async function ask(message: string) {
    setLoading(true);
    setFailed(null);
    setPending(message);
    try {
      if (projectId) {
        const outcome = await postProjectMessage(projectId, message);
        setMessages(await getProjectMessages(projectId));
        onChanged(outcome);
      } else {
        onCreated(await createProject(message)); // the new id reloads the history from the API
      }
      setPending(null);
    } catch (e) {
      setFailed((e as Error).message);
    } finally {
      setLoading(false);
    }
  }

  function send(text = input) {
    const message = text.trim();
    if (!message || loading) return;
    setInput("");
    void ask(message);
  }

  const empty = messages.length === 0 && !pending;
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
        {historyError && projectId && <ErrorBox message={historyError} onRetry={() => loadHistory(projectId)} />}
        {empty && !projectId && (
          <div className="space-y-3 text-sm text-slate-500">
            <p>Describe a small electronics project. I'll pick parts, wire them, check the circuit and save it as a project you can change by chat.</p>
            <div className="space-y-2">
              {EXAMPLES.map((ex) => (
                <button key={ex} onClick={() => send(ex)}
                  className="block w-full rounded-md border border-slate-200 px-3 py-2 text-left hover:bg-slate-50">
                  {ex}
                </button>
              ))}
            </div>
          </div>
        )}
        {messages.map((m) => <MessageBubble key={m.id} message={m} />)}
        {pending && <Bubble user text={pending} />}
        {loading && <p className="text-sm text-slate-400">Working… this can take up to a minute with the live model.</p>}
        {failed && <ErrorBox message={failed} onRetry={() => pending && void ask(pending)} />}
        {projectId && messages.length > 0 && !loading && !readOnly && (
          <div className="flex flex-wrap gap-1.5 pt-1">
            {FOLLOW_UPS.map((f) => (
              <button key={f} onClick={() => send(f)}
                className="rounded-full border border-slate-200 px-2.5 py-1 text-xs text-slate-600 hover:bg-slate-50">{f}</button>
            ))}
          </div>
        )}
        <div ref={bottom} />
      </div>
      <form className="flex gap-2 border-t border-slate-200 p-3" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <textarea value={input} onChange={(e) => setInput(e.target.value)} rows={2} disabled={loading || readOnly}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }}
          placeholder={readOnly ? "Viewing an older version: go back to the current one to make changes"
            : projectId ? "Ask for a change, e.g. use an Arduino Uno instead" : "e.g. water my plant when the soil is dry"}
          className="flex-1 resize-none rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none disabled:bg-slate-50" />
        <button type="submit" disabled={loading || readOnly || !input.trim()}
          className="rounded-md bg-slate-800 px-4 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-40">
          Send
        </button>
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
      <div className={`max-w-[90%] whitespace-pre-wrap rounded-lg px-3 py-2 text-sm ${colour}`}>
        {text}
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
    </Bubble>
  );
}
