import type { ApiErrorShape } from "../lib/api";
import { errorCopy } from "../lib/errorCopy";
import { useCopy } from "../hooks/useCopy";
import { useToast } from "./Toast";

type Props = { error: ApiErrorShape; onRetry?: () => void; disabled?: boolean; className?: string };

/**
 * A polite live region, not role="alert": notices already in the transcript at load time stay
 * silent, and only content that appears afterwards is announced.
 */
export function ErrorNotice({ error, onRetry, disabled, className }: Props) {
  const [copyState, copy] = useCopy();
  const toast = useToast();
  return (
    <div className={`error-notice${className ? ` ${className}` : ""}`} aria-live="polite">
      <p className="error-notice-text">{errorCopy(error)}</p>
      <div className="error-notice-meta">
        {error.requestId && (
          <span className="error-notice-id">
            Request ID <code>{error.requestId}</code>
            <button
              type="button"
              className="btn btn-ghost btn-compact"
              aria-label="Copy request ID"
              onClick={() => {
                copy(error.requestId);
                toast("Request ID copied");
              }}
            >
              {copyState === "copied" ? "Copied" : copyState === "failed" ? "Couldn't copy" : "Copy"}
            </button>
          </span>
        )}
        {error.retryable && onRetry && (
          <button type="button" className="btn btn-secondary btn-compact" disabled={disabled} onClick={onRetry}>
            Retry
          </button>
        )}
      </div>
    </div>
  );
}
