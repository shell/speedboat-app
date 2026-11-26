import { usePlayground } from "../state/PlaygroundContext";
import type { Turn } from "../state/types";

export function VariantPager({ turn, disabled }: { turn: Turn; disabled: boolean }) {
  const { dispatch } = usePlayground();
  const n = turn.variants.length;
  const idx = turn.activeIdx;
  const go = (to: number) => dispatch({ type: "turn/setActive", turnId: turn.id, idx: to });
  return (
    <div className="pager" role="group" aria-label="Response variants">
      <button
        type="button"
        className="btn btn-ghost btn-compact pager-btn"
        aria-label="Previous variant"
        disabled={disabled || idx === 0}
        onClick={() => go(idx - 1)}
      >
        <span aria-hidden="true">‹</span>
      </button>
      <span className="pager-label" aria-live="polite">
        v{idx + 1} of {n}
      </span>
      <button
        type="button"
        className="btn btn-ghost btn-compact pager-btn"
        aria-label="Next variant"
        disabled={disabled || idx === n - 1}
        onClick={() => go(idx + 1)}
      >
        <span aria-hidden="true">›</span>
      </button>
    </div>
  );
}
