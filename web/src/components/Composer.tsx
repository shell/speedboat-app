import { useLayoutEffect, type KeyboardEvent, type RefObject } from "react";

type Props = {
  inputRef: RefObject<HTMLTextAreaElement | null>;
  value: string;
  onChange(text: string): void;
  onSend(): void;
  onStop(): void;
  streaming: boolean;
  canSend: boolean;
  hint: string;
};

const MAX_ROWS = 10;

export function Composer({ inputRef, value, onChange, onSend, onStop, streaming, canSend, hint }: Props) {
  // Autosize: grow with content up to MAX_ROWS, then scroll inside the textarea.
  useLayoutEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    const cs = getComputedStyle(el);
    const line = parseFloat(cs.lineHeight);
    const chrome =
      parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom) +
      parseFloat(cs.borderTopWidth) + parseFloat(cs.borderBottomWidth);
    const max = line * MAX_ROWS + chrome;
    el.style.height = "auto";
    const needed = el.scrollHeight + parseFloat(cs.borderTopWidth) + parseFloat(cs.borderBottomWidth);
    el.style.height = `${Math.min(needed, max)}px`;
    el.style.overflowY = needed > max ? "auto" : "hidden";
  }, [inputRef, value]);

  const sendable = canSend && !streaming && value.trim() !== "";

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== "Enter" || e.shiftKey || e.altKey || e.metaKey || e.ctrlKey || e.nativeEvent.isComposing) return;
    e.preventDefault();
    if (sendable) onSend();
  };

  return (
    <form
      className="composer column"
      onSubmit={(e) => {
        e.preventDefault();
        if (streaming) onStop();
        else if (sendable) onSend();
      }}
    >
      <label htmlFor="composer-input" className="sr-only">
        Message
      </label>
      <div className="composer-card">
        <textarea
          id="composer-input"
          ref={inputRef}
          className="composer-input"
          rows={1}
          placeholder="Send a message"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          onKeyDown={onKeyDown}
          aria-describedby="composer-hint"
        />
        <div className="composer-bar">
          <span id="composer-hint" className="composer-hint">
            {hint}
          </span>
          <button
            type="submit"
            className={`btn ${streaming ? "btn-secondary" : "btn-primary"} composer-btn`}
            disabled={!streaming && !sendable}
          >
            <span className={streaming ? "is-hidden" : undefined}>Send</span>
            <span className={streaming ? undefined : "is-hidden"}>Stop</span>
          </button>
        </div>
      </div>
    </form>
  );
}
