import { useLayoutEffect, useRef, useState } from "react";
import type { Model } from "../lib/api";
import { errorCopy } from "../lib/errorCopy";
import type { Chat } from "../state/types";
import { TurnView } from "./TurnView";

type Props = { chat: Chat; busy: boolean; models: Model[]; onRerun(): void };

const STICK_THRESHOLD_PX = 40;

function announcement(chat: Chat): string {
  const last = chat.turns[chat.turns.length - 1];
  const v = last?.variants[last.activeIdx];
  if (!v) return "";
  switch (v.status) {
    case "streaming":
      return "Generating response.";
    case "done":
      return "Response complete.";
    case "stopped":
      return "Response stopped.";
    case "error":
      return v.error ? errorCopy(v.error) : "Request failed.";
  }
}

export function Transcript({ chat, busy, models, onRerun }: Props) {
  const scroller = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const [atBottom, setAtBottom] = useState(true);
  const runs = chat.turns.reduce((n, t) => n + t.variants.length, 0);
  const seen = useRef({ chatId: chat.id, runs });

  // Follow the stream only while the user is at the bottom. A new run or a chat switch re-sticks.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    if (seen.current.chatId !== chat.id || runs > seen.current.runs) stick.current = true;
    seen.current = { chatId: chat.id, runs };
    if (stick.current) el.scrollTop = el.scrollHeight;
  }, [chat, runs]);

  const onScroll = () => {
    const el = scroller.current;
    if (!el) return;
    const at = el.scrollHeight - el.scrollTop - el.clientHeight < STICK_THRESHOLD_PX;
    stick.current = at;
    setAtBottom(at);
  };

  const jump = () => {
    const el = scroller.current;
    if (!el) return;
    stick.current = true;
    el.scrollTop = el.scrollHeight;
  };

  return (
    <div className="transcript-wrap">
      <div className="transcript" ref={scroller} onScroll={onScroll}>
        <div className="column transcript-inner">
          {chat.turns.map((t, i) => (
            <TurnView
              key={t.id}
              turn={t}
              isLast={i === chat.turns.length - 1}
              busy={busy}
              models={models}
              onRerun={onRerun}
            />
          ))}
        </div>
      </div>
      {!atBottom && (
        <button type="button" className="btn btn-secondary btn-compact jump-latest" onClick={jump}>
          Jump to latest
        </button>
      )}
      <div className="sr-only" aria-live="polite">
        {announcement(chat)}
      </div>
    </div>
  );
}
