import { createContext, useContext, useEffect, useMemo, useReducer, useRef, type Dispatch, type ReactNode } from "react";
import { reducer } from "./reducer";
import { loadState, parsePersisted, safeWrite, serializeState, STORAGE_KEY } from "./persist";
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

function init(): PlaygroundState {
  let raw: string | null = null;
  try {
    raw = storage()?.getItem(STORAGE_KEY) ?? null;
  } catch {
    raw = null;
  }
  return loadState(raw, { newId: () => crypto.randomUUID(), now: Date.now() });
}

function persist(s: PlaygroundState) {
  const st = storage();
  if (st) safeWrite(st, STORAGE_KEY, serializeState(s));
}

export function PlaygroundProvider({ children }: { children: ReactNode }) {
  const [state, dispatch] = useReducer(reducer, undefined, init);
  const latest = useRef(state);

  useEffect(() => {
    latest.current = state;
    const t = setTimeout(() => persist(state), PERSIST_DEBOUNCE_MS);
    return () => clearTimeout(t);
  }, [state]);

  // Flush the pending debounce on reload/close so the last keystrokes survive.
  useEffect(() => {
    const flush = () => persist(latest.current);
    window.addEventListener("pagehide", flush);
    return () => window.removeEventListener("pagehide", flush);
  }, []);

  // Another tab wrote its state: fold it in instead of overwriting it on our next write.
  // `storage` only fires in *other* tabs, and a no-op merge keeps the same state object,
  // so the debounced write above does not echo back and forth between tabs.
  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key !== STORAGE_KEY || e.newValue === null) return;
      const incoming = parsePersisted(e.newValue);
      if (incoming) dispatch({ type: "state/merge", incoming });
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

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
