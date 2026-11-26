type Props = { value: string; onChange(text: string): void };

export function SystemPrompt({ value, onChange }: Props) {
  const firstLine = value.split("\n").find((l) => l.trim())?.trim();
  return (
    <details className="system column">
      <summary className="system-summary">
        <span className="system-label">System prompt</span>
        <span className={`system-preview${firstLine ? "" : " is-empty"}`}>{firstLine ?? "No system prompt"}</span>
      </summary>
      <label htmlFor="system-input" className="sr-only">
        System prompt
      </label>
      <textarea
        id="system-input"
        className="input textarea system-input"
        rows={4}
        placeholder="You are a concise senior engineer."
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      <p className="help">Sent as the first message of every request in this chat. Applies to the next run.</p>
    </details>
  );
}
