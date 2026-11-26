import type { Model } from "../lib/api";
import { useState } from "react";
import { useCopy } from "../hooks/useCopy";
import type { Turn } from "../state/types";
import { CompareView } from "./CompareView";
import { ErrorNotice } from "./ErrorNotice";
import { Markdown } from "./Markdown";
import { VariantMeta } from "./VariantMeta";
import { VariantPager } from "./VariantPager";

type Props = { turn: Turn; isLast: boolean; busy: boolean; models: Model[]; onRerun(): void };

export function TurnView({ turn, isLast, busy, models, onRerun }: Props) {
  const v = turn.variants[turn.activeIdx];
  const [copyState, copy] = useCopy();
  const isStreaming = v.status === "streaming";
  const [compare, setCompare] = useState(false);
  const multi = turn.variants.length >= 2;
  const turnStreaming = turn.variants.some((x) => x.status === "streaming");
  const comparing = compare && multi;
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

        {comparing ? (
          <CompareView turn={turn} models={models} />
        ) : (
          <>
          {v.content ? <Markdown content={v.content} /> : isStreaming && <span className="caret" aria-hidden="true" />}
          {v.status === "stopped" && !v.content && <p className="msg-empty">Stopped before the first token.</p>}

          {v.status === "error" && v.error && (
            <ErrorNotice error={v.error} onRetry={isLast ? onRerun : undefined} disabled={busy} />
          )}
          </>
        )}

        <div className="msg-footer">
          {comparing ? <span /> : <VariantMeta variant={v} pricing={pricing} />}
          <div className="msg-actions">
            {multi && (
              <>
                <VariantPager turn={turn} disabled={turnStreaming} />
                <button
                  type="button"
                  className="btn btn-ghost btn-compact"
                  aria-pressed={comparing}
                  disabled={turnStreaming}
                  onClick={() => setCompare(!compare)}
                >
                  Compare
                </button>
              </>
            )}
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
