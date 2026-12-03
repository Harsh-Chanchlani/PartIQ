import { useEffect, useRef, useState } from "react";
import { generateFromChat } from "../api";
import { isResult, type ChatTurn, type GenerateResponse } from "../types";
import ErrorBox from "./ErrorBox";

interface Props {
  onResult: (result: GenerateResponse) => void;
}

interface Failed {
  message: string;
  history: ChatTurn[];
  error: string;
}

const EXAMPLES = [
  "Water my balcony plant automatically when the soil is dry, with Wi-Fi.",
  "Beep when the water tank is almost empty. I have an Arduino Uno.",
  "Turn on a light when someone walks past at night.",
];

export default function Chat({ onResult }: Props) {
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [sending, setSending] = useState<string | null>(null); // message shown while its request runs or failed
  const [failed, setFailed] = useState<Failed | null>(null);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => { bottom.current?.scrollIntoView({ behavior: "smooth" }); }, [turns, loading, failed]);

  async function ask(message: string, history: ChatTurn[]) {
    setLoading(true);
    setFailed(null);
    setSending(message);
    try {
      const response = await generateFromChat(message, history);
      let reply: string;
      if (isResult(response)) {
        onResult(response);
        reply = response.explanation || "Your project is ready. See the tabs on the right.";
      } else {
        reply = "A few questions before I design this:\n" + response.questions.map((q, i) => `${i + 1}. ${q}`).join("\n");
      }
      setTurns([...history, { role: "user", content: message }, { role: "assistant", content: reply }]);
      setSending(null);
    } catch (e) {
      setFailed({ message, history, error: (e as Error).message });
    } finally {
      setLoading(false);
    }
  }

  function send(text = input) {
    const message = text.trim();
    if (!message || loading) return;
    setInput("");
    void ask(message, turns);
  }

  // A pending or failed message is shown but not committed to history until it gets an answer.
  const pending = sending;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="min-h-0 flex-1 space-y-3 overflow-y-auto p-4">
        {turns.length === 0 && !pending && (
          <div className="space-y-3 text-sm text-slate-500">
            <p>Describe a small electronics project. I'll pick parts, wire them, check the circuit and write the code.</p>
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
        {turns.map((t, i) => <Bubble key={i} turn={t} />)}
        {pending && <Bubble turn={{ role: "user", content: pending }} />}
        {loading && <p className="text-sm text-slate-400">Designing… this can take up to a minute with the live model.</p>}
        {failed && <ErrorBox message={failed.error} onRetry={() => void ask(failed.message, failed.history)} />}
        <div ref={bottom} />
      </div>
      <form className="flex gap-2 border-t border-slate-200 p-3" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <textarea value={input} onChange={(e) => setInput(e.target.value)} rows={2} disabled={loading}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }}
          placeholder="e.g. water my plant when the soil is dry"
          className="flex-1 resize-none rounded-md border border-slate-300 px-3 py-2 text-sm focus:border-slate-500 focus:outline-none disabled:bg-slate-50" />
        <button type="submit" disabled={loading || !input.trim()}
          className="rounded-md bg-slate-800 px-4 text-sm font-medium text-white hover:bg-slate-700 disabled:opacity-40">
          Send
        </button>
      </form>
    </div>
  );
}

function Bubble({ turn }: { turn: ChatTurn }) {
  const user = turn.role === "user";
  return (
    <div className={`flex ${user ? "justify-end" : "justify-start"}`}>
      <div className={`max-w-[85%] whitespace-pre-wrap rounded-lg px-3 py-2 text-sm ${user ? "bg-slate-800 text-white" : "bg-slate-100 text-slate-800"}`}>
        {turn.content}
      </div>
    </div>
  );
}
