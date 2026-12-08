import type { ReactNode } from "react";
import CitationChip from "./Citation";

// The small subset of markdown the model writes: headings, **bold**, `code`, bullet and numbered lists,
// paragraphs, and datasheet citations written as [file.pdf p.N] (shown as the same chip as the Parts tab).
const INLINE = /(\*\*[^*]+\*\*|`[^`]+`|\[[^[\]]+?\.pdf\s+p\.?\s*\d+\])/gi;
const CITATION = /^\[([^[\]]+?\.pdf)\s+p\.?\s*(\d+)\]$/i;

function inline(text: string): ReactNode[] {
  return text.split(INLINE).filter(Boolean).map((piece, i) => {
    if (piece.startsWith("**") && piece.endsWith("**")) return <strong key={i} className="font-semibold">{piece.slice(2, -2)}</strong>;
    if (piece.startsWith("`") && piece.endsWith("`")) return <code key={i} className="rounded bg-slate-200/60 px-1 font-mono text-[0.85em]">{piece.slice(1, -1)}</code>;
    const cite = CITATION.exec(piece);
    if (cite) return <CitationChip key={i} citation={{ file: cite[1], page: Number(cite[2]) }} />;
    return piece;
  });
}

type Block =
  | { kind: "heading"; text: string }
  | { kind: "para"; lines: string[] }
  | { kind: "ul" | "ol"; items: string[] };

function parse(text: string): Block[] {
  const blocks: Block[] = [];
  const last = () => blocks[blocks.length - 1];
  for (const raw of text.replace(/\r/g, "").split("\n")) {
    const line = raw.trimEnd();
    if (!line.trim()) { blocks.push({ kind: "para", lines: [] }); continue; }
    const heading = /^\s*#{1,6}\s+(.*)$/.exec(line) ?? /^\s*\*\*([^*]+)\*\*:?\s*$/.exec(line);
    const bullet = /^\s*[-*•]\s+(.*)$/.exec(line);
    const numbered = /^\s*\d+[.)]\s+(.*)$/.exec(line);
    if (heading) blocks.push({ kind: "heading", text: heading[1].replace(/\*\*/g, "") });
    else if (bullet || numbered) {
      const kind = bullet ? "ul" : "ol";
      const item = (bullet ?? numbered)![1];
      const prev = last();
      if (prev && prev.kind === kind) prev.items.push(item);
      else blocks.push({ kind, items: [item] });
    } else {
      const prev = last();
      if (prev && prev.kind === "para" && prev.lines.length) prev.lines.push(line.trim());
      else if (prev && (prev.kind === "ul" || prev.kind === "ol") && /^\s{2,}/.test(raw)) prev.items[prev.items.length - 1] += ` ${line.trim()}`;
      else blocks.push({ kind: "para", lines: [line.trim()] });
    }
  }
  return blocks.filter((b) => b.kind !== "para" || b.lines.length > 0);
}

/** Render model-written text (replies, explanations) as tidy blocks instead of raw markdown. */
export default function Markdown({ text, className = "" }: { text: string; className?: string }) {
  return (
    <div className={`space-y-1.5 break-words ${className}`}>
      {parse(text).map((b, i) => {
        if (b.kind === "heading") return <p key={i} className="pt-1 font-semibold first:pt-0">{inline(b.text)}</p>;
        if (b.kind === "para") return <p key={i}>{b.lines.map((l, j) => <span key={j}>{j > 0 && <br />}{inline(l)}</span>)}</p>;
        const List = b.kind === "ul" ? "ul" : "ol";
        return (
          <List key={i} className={`space-y-0.5 pl-5 ${b.kind === "ul" ? "list-disc" : "list-decimal"}`}>
            {b.items.map((item, j) => <li key={j}>{inline(item)}</li>)}
          </List>
        );
      })}
    </div>
  );
}
