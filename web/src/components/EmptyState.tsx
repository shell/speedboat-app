import { STARTER_PROMPTS as SUGGESTIONS } from "../lib/simulate";

export function EmptyState({ onPick }: { onPick(text: string): void }) {
  return (
    <div className="empty">
      <div className="column empty-inner">
        <h1 className="empty-title">Pick a model and send a prompt.</h1>
        <p className="empty-sub">Or start from one of these:</p>
        <ul className="suggestions">
          {SUGGESTIONS.map((s) => (
            <li key={s}>
              <button type="button" className="suggestion" onClick={() => onPick(s)}>
                {s}
              </button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
