import type { Pricing } from "../lib/api";
import { formatMeta } from "../lib/cost";
import { useCopy } from "../hooks/useCopy";
import type { Variant } from "../state/types";

export function VariantMeta({ variant, pricing }: { variant: Variant; pricing: Pricing | undefined }) {
  const m = formatMeta(variant, pricing);
  const [copyState, copy] = useCopy();
  const id = variant.meta.requestId;
  return (
    <div className="meta" aria-label="Response details">
      <span title="Time to first token, measured in the browser">TTFT {m.ttft ?? "—"}</span>
      <span aria-hidden="true">·</span>
      <span title="Output tokens per second after the first token">{m.speed ?? "— tok/s"}</span>
      <span aria-hidden="true">·</span>
      <span title="Prompt → completion tokens. ≈ means estimated until the final usage arrives.">{m.tokens}</span>
      <span aria-hidden="true">·</span>
      <span title="Cost from the model's list price">{m.cost}</span>
      {id && (
        <>
          <span aria-hidden="true">·</span>
          <button
            type="button"
            className="meta-id"
            title={`Request ID ${id}. Click to copy.`}
            aria-label={`Copy request ID ${id}`}
            onClick={() => copy(id)}
          >
            {copyState === "copied" ? "Copied" : copyState === "failed" ? "Couldn't copy" : `ID ${id.slice(0, 8)}`}
          </button>
        </>
      )}
    </div>
  );
}
