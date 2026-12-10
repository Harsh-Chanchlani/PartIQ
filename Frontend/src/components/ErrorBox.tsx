import { XOctagon } from "./Icons";

interface Props {
  message: string;
  onRetry?: () => void;
}

/** Inline error (FAIL style: icon + text) with an optional Retry button. */
export default function ErrorBox({ message, onRetry }: Props) {
  return (
    <div className="flex items-start justify-between gap-3 rounded-[var(--radius-control)] border border-fail/30 bg-fail-tint px-3 py-2 text-sm text-fail" role="alert">
      <span className="flex items-start gap-2"><XOctagon size={16} className="mt-0.5 shrink-0" /> {message}</span>
      {onRetry && (
        <button onClick={onRetry} className="btn-secondary shrink-0 px-2 py-0.5 text-xs">Retry</button>
      )}
    </div>
  );
}
