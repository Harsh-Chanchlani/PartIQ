interface Props {
  message: string;
  onRetry?: () => void;
}

/** Inline error with an optional Retry button. */
export default function ErrorBox({ message, onRetry }: Props) {
  return (
    <div className="flex items-start justify-between gap-3 rounded-md border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-800" role="alert">
      <span>{message}</span>
      {onRetry && (
        <button onClick={onRetry} className="shrink-0 rounded border border-red-300 bg-white px-2 py-0.5 text-xs font-medium hover:bg-red-100">
          Retry
        </button>
      )}
    </div>
  );
}
