import { useEffect, useState } from "react";
import { relativeTime } from "../lib/time";
import { usePlayground } from "../state/PlaygroundContext";

type Props = { onNewChat(): void; onDeleteChat(id: string): void; onSelectChat(id: string): void };

function useNow(intervalMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), intervalMs);
    return () => clearInterval(t);
  }, [intervalMs]);
  return now;
}

export function Sidebar({ onNewChat, onDeleteChat, onSelectChat }: Props) {
  const { state } = usePlayground();
  const now = useNow(30_000);
  const chats = [...state.chats].sort((a, b) => b.updatedAt - a.updatedAt);

  return (
    <aside className="sidebar">
      <div className="sidebar-head">
        <span className="brand">
          Parasail <span className="brand-sub">Playground</span>
        </span>
      </div>
      <div className="sidebar-actions">
        <button type="button" className="btn btn-secondary btn-compact sidebar-new" onClick={onNewChat}>
          New chat
        </button>
      </div>
      <nav className="chat-list" aria-label="Chats">
        <ul>
          {chats.map((c) => {
            const active = c.id === state.activeChatId;
            const streaming = c.turns.some((t) => t.variants.some((v) => v.status === "streaming"));
            return (
              <li key={c.id} className={`chat-item${active ? " is-active" : ""}`}>
                <button
                  type="button"
                  className="chat-select"
                  aria-current={active ? "page" : undefined}
                  onClick={() => onSelectChat(c.id)}
                >
                  <span className="chat-title">{c.title}</span>
                  <span className="chat-time">
                    {streaming ? (
                      <>
                        <span className="dot" aria-hidden="true" />
                        Streaming
                      </>
                    ) : (
                      relativeTime(c.updatedAt, now)
                    )}
                  </span>
                </button>
                <button
                  type="button"
                  className="chat-delete"
                  aria-label={`Delete chat "${c.title}"`}
                  title="Delete chat"
                  onClick={() => {
                    if (window.confirm(`Delete "${c.title}"? This can't be undone.`)) onDeleteChat(c.id);
                  }}
                >
                  <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
                    <path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
                  </svg>
                </button>
              </li>
            );
          })}
        </ul>
      </nav>
    </aside>
  );
}
