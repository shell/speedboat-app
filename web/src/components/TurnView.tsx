import type { Model } from "../lib/api";
import { errorCopy } from "../lib/errorCopy";
import { useCopy } from "../hooks/useCopy";
import type { Turn } from "../state/types";
import { Markdown } from "./Markdown";
import { VariantMeta } from "./VariantMeta";

type Props = { turn: Turn; isLast: boolean; busy: boolean; models: Model[]; onRerun(): void };

export function TurnView({ turn, isLast, busy, models, onRerun }: Props) {
  const v = turn.variants[turn.activeIdx];
  const [copyState, copy] = useCopy();
  const isStreaming = v.status === "streaming";
  const pricing = models.find((m) => m.id === v.model)?.pricing;

  return (
    <article className="turn">
      <div className="msg msg-user">
        <div className="msg-label">You</div>
        <div className="msg-user-text">{turn.user}</div>
      </div>

      <div className={`msg msg-assistant${isStreaming ? " is-streaming" : ""}`} aria-busy={isStreaming}>
        <div className="msg-label">
          <span className="mono">{v.model}</span>
          {v.status === "stopped" && <span className="tag tag-warning">Stopped</span>}
          {v.status === "error" && v.content && <span className="tag tag-danger">Incomplete</span>}
        </div>

        {v.content ? <Markdown content={v.content} /> : isStreaming && <span className="caret" aria-hidden="true" />}
        {v.status === "stopped" && !v.content && <p className="msg-empty">Stopped before the first token.</p>}

        {v.status === "error" && v.error && (
          <div className="variant-error" role="alert">
            <span>{errorCopy(v.error)}</span>
            {v.error.requestId && (
              <span className="variant-error-id">
                Request ID <code>{v.error.requestId}</code>
              </span>
            )}
          </div>
        )}

        <div className="msg-footer">
          <VariantMeta variant={v} pricing={pricing} />
          <div className="msg-actions">
            <button
              type="button"
              className="btn btn-ghost btn-compact"
              disabled={!v.content}
              onClick={() => copy(v.content)}
            >
              {copyState === "copied" ? "Copied" : copyState === "failed" ? "Couldn't copy" : "Copy response"}
            </button>
            {isLast && (
              <button type="button" className="btn btn-ghost btn-compact" disabled={busy} onClick={onRerun}>
                Re-run
              </button>
            )}
          </div>
        </div>
      </div>
    </article>
  );
}
