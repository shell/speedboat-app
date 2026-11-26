import type { Model } from "../lib/api";
import { diffSettings } from "../lib/diff";
import type { Turn, Variant } from "../state/types";
import { ErrorNotice } from "./ErrorNotice";
import { Markdown } from "./Markdown";
import { VariantMeta } from "./VariantMeta";

function Column({ variant, label, models }: { variant: Variant; label: string; models: Model[] }) {
  const streaming = variant.status === "streaming";
  return (
    <section className="compare-col" aria-label={label} aria-busy={streaming}>
      <div className="msg-label">
        <span>{label}</span>
        <span className="mono">{variant.model}</span>
        {variant.status === "stopped" && <span className="tag tag-warning">Stopped</span>}
        {variant.status === "error" && variant.content && <span className="tag tag-danger">Incomplete</span>}
      </div>
      {variant.content ? (
        <Markdown content={variant.content} />
      ) : streaming ? (
        <span className="caret" aria-hidden="true" />
      ) : variant.status === "stopped" ? (
        <p className="msg-empty">Stopped before the first token.</p>
      ) : null}
      {variant.status === "error" && variant.error && <ErrorNotice error={variant.error} disabled />}
      <div className="compare-meta">
        <VariantMeta variant={variant} pricing={models.find((m) => m.id === variant.model)?.pricing} />
      </div>
    </section>
  );
}

/** Previous variant on the left, the active one on the right (or v2 when v1 is active). */
export function CompareView({ turn, models }: { turn: Turn; models: Model[] }) {
  const right = turn.activeIdx;
  const left = right === 0 ? 1 : right - 1;
  const a = turn.variants[left];
  const b = turn.variants[right];
  const changes = diffSettings(a, b);
  return (
    <div className="compare">
      <p className="compare-diff">{changes.length ? `What changed: ${changes.join(" · ")}` : "Same settings"}</p>
      <div className="compare-grid">
        <Column variant={a} label={`v${left + 1}`} models={models} />
        <Column variant={b} label={`v${right + 1}`} models={models} />
      </div>
    </div>
  );
}
