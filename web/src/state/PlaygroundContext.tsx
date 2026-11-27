import { createContext, useContext, useEffect, useMemo, useReducer, useRef, type Dispatch, type ReactNode } from "react";
import { reducer } from "./reducer";
import { loadState, safeWrite, serializeState } from "./persist";
import type { Action, Chat, PlaygroundState } from "./types";

type Playground = { state: PlaygroundState; dispatch: Dispatch<Action>; activeChat: Chat };

const PlaygroundCtx = createContext<Playground | null>(null);

const PERSIST_DEBOUNCE_MS = 300;

// Accessing window.localStorage itself can throw (blocked storage, some private modes).
function storage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

function init(storageKey: string): PlaygroundState {
  let raw: string | null = null;
  try {
    raw = storage()?.getItem(storageKey) ?? null;
  } catch {
    raw = null;
  }
  return loadState(raw, { newId: () => crypto.randomUUID(), now: Date.now() });
}

function persist(storageKey: string, s: PlaygroundState) {
  const st = storage();
  if (st) safeWrite(st, storageKey, serializeState(s));
}

export function PlaygroundProvider({ storageKey, children }: { storageKey: string; children: ReactNode }) {
  const [state, dispatch] = useReducer(reducer, storageKey, init);
  const latest = useRef(state);

  useEffect(() => {
    latest.current = state;
    const t = setTimeout(() => persist(storageKey, state), PERSIST_DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [state, storageKey]);

  // Flush the pending debounce on reload/close so the last keystrokes survive.
  useEffect(() => {
    const flush = () => persist(storageKey, latest.current);
    window.addEventListener("pagehide", flush);
    return () => {
      window.removeEventListener("pagehide", flush);
      // Unmount (sign-out, session loss) must not drop the pending debounce.
      flush();
    };
  }, [storageKey]);

  const activeChat = state.chats.find((c) => c.id === state.activeChatId) ?? null;

  // loadState always yields a chat and the sidebar replaces the last chat before deleting it;
  // this only guards against an empty state slipping through.
  useEffect(() => {
    if (!activeChat) dispatch({ type: "chat/new", id: crypto.randomUUID(), now: Date.now() });
  }, [activeChat]);

  const value = useMemo(() => (activeChat ? { state, dispatch, activeChat } : null), [state, activeChat]);
  if (!value) return null;
  return <PlaygroundCtx.Provider value={value}>{children}</PlaygroundCtx.Provider>;
}

export function usePlayground(): Playground {
  const ctx = useContext(PlaygroundCtx);
  if (!ctx) throw new Error("usePlayground must be used inside <PlaygroundProvider>");
  return ctx;
}
