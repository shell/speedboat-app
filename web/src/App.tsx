import { useEffect, useRef, useState } from "react";
import type { Faults, Me } from "./lib/api";
import { useConfig } from "./hooks/useConfig";
import { useModels } from "./hooks/useModels";
import { useRunner } from "./hooks/useRunner";
import { useSimulation } from "./hooks/useSimulation";
import { usePlayground } from "./state/PlaygroundContext";
import { Composer } from "./components/Composer";
import { EmptyState } from "./components/EmptyState";
import { Footer } from "./components/Footer";
import { Header } from "./components/Header";
import { Sidebar } from "./components/Sidebar";
import { SystemPrompt } from "./components/SystemPrompt";
import { ToastProvider, useToast } from "./components/Toast";
import { decodeShare } from "./lib/share";
import { Transcript } from "./components/Transcript";

const NO_FAULTS: Faults = { simulate: null, dropAfter: null };

function isEditable(t: EventTarget | null): boolean {
  if (!(t instanceof HTMLElement)) return false;
  return t.isContentEditable || t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT";
}

export default function App({ me, onSignOut }: { me: Me; onSignOut: () => void }) {
  return (
    <ToastProvider>
      <AppView me={me} onSignOut={onSignOut} />
    </ToastProvider>
  );
}

function AppView({ me, onSignOut }: { me: Me; onSignOut: () => void }) {
  const { state, activeChat, dispatch } = usePlayground();
  const models = useModels();
  const config = useConfig();
  // Sticky until cleared: lives for the page session, not persisted across reloads.
  const [faults, setFaults] = useState<Faults>(NO_FAULTS);
  const runner = useRunner(config.faultsEnabled ? faults : NO_FAULTS, models.models);
  const composer = useRef<HTMLTextAreaElement>(null);
  const toast = useToast();
  const [shareInvalid, setShareInvalid] = useState(false);

  // The simulation loop reads the chat after each response, so it needs the latest one.
  const chatRef = useRef(activeChat);
  chatRef.current = activeChat;
  const simulation = useSimulation({
    send: runner.send,
    stopRun: runner.stop,
    lastReply: () => {
      const last = chatRef.current.turns[chatRef.current.turns.length - 1];
      return last?.variants[last.activeIdx]?.content ?? "";
    },
    setDraft: (text) => dispatch({ type: "chat/setDraft", text }),
    onEnd: toast,
  });

  // Import a share link once on startup. The ref guards StrictMode's double effect run, and the
  // hash is cleared before decoding so a reload never imports twice.
  const importStarted = useRef(false);
  useEffect(() => {
    if (importStarted.current) return;
    importStarted.current = true;
    const m = /^#s=(.*)$/.exec(window.location.hash);
    if (!m) return;
    history.replaceState(null, "", window.location.pathname + window.location.search);
    void decodeShare(m[1]).then((payload) => {
      if (!payload) return setShareInvalid(true);
      dispatch({ type: "chat/importShared", id: crypto.randomUUID(), payload, now: Date.now() });
      toast("Opened a shared chat. Your edits stay in this browser.");
    });
  }, [dispatch, toast]);

  const focusComposer = (caretToEnd = false) => {
    // After a state change the textarea re-renders with the new value; focus on the next frame.
    requestAnimationFrame(() => {
      const el = composer.current;
      if (!el) return;
      el.focus();
      if (caretToEnd) el.setSelectionRange(el.value.length, el.value.length);
    });
  };

  const stop = () => {
    runner.stop();
    focusComposer();
  };

  const { streaming, stop: stopRun } = runner;
  const rerunRef = useRef(() => {});
  rerunRef.current = () => {
    runner.rerun();
    focusComposer();
  };
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Enter" && (e.metaKey || e.ctrlKey) && !e.isComposing) {
        e.preventDefault();
        rerunRef.current();
      } else if (e.key === "Escape" && streaming) {
        e.preventDefault();
        stopRun();
        composer.current?.focus();
      } else if (e.key === "/" && !e.metaKey && !e.ctrlKey && !e.altKey && !isEditable(e.target)) {
        e.preventDefault();
        composer.current?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [streaming, stopRun]);

  const activeStreaming = activeChat.turns.some((t) => t.variants.some((v) => v.status === "streaming"));
  const hint = runner.streaming
    ? activeStreaming
      ? "Streaming. Esc to stop."
      : "A response is still streaming in another chat. Esc to stop it."
    : activeChat.model
      ? "Enter to send, Shift+Enter for a new line"
      : models.status === "loading"
        ? "Loading models…"
        : "Pick a model to send.";

  return (
    <div className="app">
      <Sidebar
        onSelectChat={(id) => dispatch({ type: "chat/select", id })}
        onNewChat={() => {
          // An untouched chat is already "new": reuse it instead of stacking empty entries.
          if (activeChat.turns.length > 0) {
            dispatch({ type: "chat/new", id: crypto.randomUUID(), now: Date.now(), model: activeChat.model });
          }
          focusComposer();
        }}
        onDeleteChat={(id) => {
          const chat = state.chats.find((c) => c.id === id);
          if (!chat) return;
          if (chat.turns.some((t) => t.variants.some((v) => v.status === "streaming"))) runner.stop();
          // Never leave the list empty: create the replacement first, then delete.
          if (state.chats.length === 1) {
            dispatch({ type: "chat/new", id: crypto.randomUUID(), now: Date.now(), model: chat.model });
          }
          dispatch({ type: "chat/delete", id });
          focusComposer();
        }}
      />
      <main className="main">
        <Header models={models} me={me} onSignOut={onSignOut} />
        {shareInvalid && (
          <div className="share-banner" role="status">
            <p>This share link is invalid or incomplete.</p>
            <button type="button" className="btn btn-ghost btn-compact" onClick={() => setShareInvalid(false)}>
              Dismiss
            </button>
          </div>
        )}
        <SystemPrompt
          key={activeChat.id}
          value={activeChat.systemPrompt}
          onChange={(text) => dispatch({ type: "chat/setSystemPrompt", text })}
        />
        {activeChat.turns.length === 0 ? (
          <EmptyState
            onPick={(text) => {
              dispatch({ type: "chat/setDraft", text });
              focusComposer(true);
            }}
          />
        ) : (
          <Transcript
            chat={activeChat}
            busy={runner.streaming}
            models={models.models}
            onRerun={() => {
              runner.rerun();
              focusComposer();
            }}
          />
        )}
        <Composer
          inputRef={composer}
          value={activeChat.draft}
          onChange={(text) => dispatch({ type: "chat/setDraft", text })}
          onSend={() => {
            runner.send(activeChat.draft);
            focusComposer();
          }}
          onStop={stop}
          streaming={runner.streaming}
          canSend={activeChat.model !== ""}
          hint={hint}
        />
        <Footer
          config={config}
          faults={faults}
          onFaults={setFaults}
          simulation={{
            running: simulation.running,
            // Needs a model, and starts from an idle composer.
            canStart: activeChat.model !== "" && !runner.streaming,
            onStart: simulation.start,
            onStop: simulation.stop,
          }}
        />
      </main>
    </div>
  );
}
