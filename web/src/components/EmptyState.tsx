const SUGGESTIONS = [
  "Explain prompt caching in 3 bullets.",
  "Write a Python function that retries an HTTP call with exponential backoff.",
  "When should I fine-tune instead of writing a longer system prompt?",
];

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
