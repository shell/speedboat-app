import { useLayoutEffect, useRef, useState } from "react";
import type { Model } from "../lib/api";
import { errorCopy } from "../lib/errorCopy";
import { isUpwardScrollKey, nextStick } from "../lib/scroll";
import type { Chat } from "../state/types";
import { TurnView } from "./TurnView";

type Props = { chat: Chat; busy: boolean; models: Model[]; onRerun(): void };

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
  const lastTop = useRef(0);
  const touchY = useRef<number | null>(null);
  const [following, setFollowing] = useState(true);
  const runs = chat.turns.reduce((n, t) => n + t.variants.length, 0);
  const seen = useRef({ chatId: chat.id, runs });

  const setStick = (v: boolean) => {
    stick.current = v;
    setFollowing(v);
  };

  // Programmatic scroll: record the resulting position so the scroll event it fires isn't read as
  // user movement.
  const toBottom = (el: HTMLDivElement) => {
    el.scrollTop = el.scrollHeight;
    lastTop.current = el.scrollTop;
  };

  // Follow the stream only while attached. A new run or a chat switch re-attaches.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    if (seen.current.chatId !== chat.id || runs > seen.current.runs) setStick(true);
    seen.current = { chatId: chat.id, runs };
    if (stick.current) toBottom(el);
  }, [chat, runs]);

  const onScroll = () => {
    const el = scroller.current;
    if (!el) return;
    const next = nextStick(stick.current, {
      prevTop: lastTop.current,
      top: el.scrollTop,
      scrollHeight: el.scrollHeight,
      clientHeight: el.clientHeight,
    });
    lastTop.current = el.scrollTop;
    if (next !== stick.current) setStick(next);
  };

  // Input-level intent, so the next delta can't snap back before the scroll event lands.
  const detach = () => {
    if (stick.current) setStick(false);
  };

  const jump = () => {
    const el = scroller.current;
    if (!el) return;
    setStick(true);
    toBottom(el);
  };

  return (
    <div className="transcript-wrap">
      <div
        className="transcript"
        ref={scroller}
        tabIndex={0}
        role="region"
        aria-label="Conversation"
        onScroll={onScroll}
        onWheel={(e) => {
          if (e.deltaY < 0) detach();
        }}
        onTouchStart={(e) => {
          touchY.current = e.touches[0]?.clientY ?? null;
        }}
        onTouchMove={(e) => {
          const y = e.touches[0]?.clientY;
          // Finger moving down scrolls the content up.
          if (y !== undefined && touchY.current !== null && y > touchY.current) detach();
          touchY.current = y ?? null;
        }}
        onKeyDown={(e) => {
          if (isUpwardScrollKey(e)) detach();
        }}
      >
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
      {!following && (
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
