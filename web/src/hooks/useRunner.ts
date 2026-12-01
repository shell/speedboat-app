import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, newRequestId, streamChat, toShape, type ApiErrorShape, type ChatMessage, type Faults, type Model } from "../lib/api";
import { costUsd } from "../lib/cost";
import { promptEstimate, requestBody } from "../lib/params";
import { buildMessages } from "../state/messages";
import { usePlayground } from "../state/PlaygroundContext";
import type { Chat } from "../state/types";

type InFlight = { controller: AbortController; variantId: string };

/** How a run ended, for callers that wait on it (the activity simulation). */
export type RunResult = { status: "done" | "stopped" } | { status: "error"; error: ApiErrorShape };

function chatIsStreaming(c: Chat): boolean {
  return c.turns.some((t) => t.variants.some((v) => v.status === "streaming"));
}

/**
 * Owns the single in-flight chat request. The stream writes into its variant by id, so it keeps
 * flowing if the user switches chats; stop() aborts it regardless of which chat is shown.
 */
export function useRunner(faults: Faults, models: Model[]) {
  const { activeChat, dispatch } = usePlayground();
  const inflight = useRef<InFlight | null>(null);
  const [streaming, setStreaming] = useState(false);
  // Read pricing at finish time, so a run started before /api/models resolved still gets a cost.
  const modelsRef = useRef(models);
  useEffect(() => {
    modelsRef.current = models;
  }, [models]);

  useEffect(() => () => inflight.current?.controller.abort(), []);

  const run = useCallback(
    async (variantId: string, requestId: string, chat: Chat, messages: ChatMessage[]): Promise<RunResult> => {
      const controller = new AbortController();
      inflight.current = { controller, variantId };
      setStreaming(true);
      const start = performance.now();
      const elapsed = () => performance.now() - start;
      try {
        const res = await streamChat(requestBody(chat.model, chat.params, messages), {
          requestId,
          signal: controller.signal,
          faults,
          onFirstToken: () => dispatch({ type: "variant/meta", variantId, meta: { ttftMs: elapsed() } }),
          onDelta: (text) => dispatch({ type: "variant/delta", variantId, text }),
        });
        const durationMs = elapsed();
        if (res.outcome === "done") {
          const u = res.usage;
          dispatch({
            type: "variant/meta",
            variantId,
            meta: u
              ? {
                  durationMs,
                  promptTokens: u.prompt_tokens,
                  completionTokens: u.completion_tokens,
                  costUsd: costUsd(
                    modelsRef.current.find((m) => m.id === chat.model)?.pricing,
                    u.prompt_tokens,
                    u.completion_tokens,
                  ),
                }
              : { durationMs },
          });
          dispatch({ type: "variant/finish", variantId, status: "done", now: Date.now() });
          return { status: "done" };
        }
        dispatch({ type: "variant/meta", variantId, meta: { durationMs } });
        dispatch({ type: "variant/finish", variantId, status: "stopped", now: Date.now() });
        return { status: "stopped" };
      } catch (e) {
        const error: ApiErrorShape =
          e instanceof ApiError
            ? toShape(e)
            : {
                type: "unknown_error",
                code: 0,
                message: e instanceof Error ? e.message : "Unexpected error",
                requestId,
                retryable: true,
              };
        dispatch({ type: "variant/meta", variantId, meta: { durationMs: elapsed() } });
        dispatch({ type: "variant/finish", variantId, status: "error", error, now: Date.now() });
        return { status: "error", error };
      } finally {
        if (inflight.current?.variantId === variantId) {
          inflight.current = null;
          setStreaming(false);
        }
      }
    },
    [dispatch, faults],
  );

  // The ref check is synchronous, so a double Enter can't start two requests before React re-renders.
  const busy = useCallback(() => inflight.current !== null || chatIsStreaming(activeChat), [activeChat]);

  /** Starts a run; resolves when it ends, or to null when it could not start (empty text, no model, busy). */
  const send = useCallback(
    (text: string): Promise<RunResult | null> => {
      const user = text.trim();
      if (!user || !activeChat.model || busy()) return Promise.resolve(null);
      const messages = buildMessages(activeChat.turns, activeChat.systemPrompt, user);
      const variantId = crypto.randomUUID();
      const requestId = newRequestId();
      dispatch({
        type: "turn/send",
        turnId: crypto.randomUUID(),
        variantId,
        user,
        requestId,
        promptTokensEstimate: promptEstimate(messages),
        now: Date.now(),
      });
      return run(variantId, requestId, activeChat, messages);
    },
    [activeChat, busy, dispatch, run],
  );

  const rerun = useCallback(() => {
    const last = activeChat.turns[activeChat.turns.length - 1];
    if (!last || !activeChat.model || busy()) return;
    const messages = buildMessages(activeChat.turns.slice(0, -1), activeChat.systemPrompt, last.user);
    const variantId = crypto.randomUUID();
    const requestId = newRequestId();
    dispatch({ type: "turn/rerun", variantId, requestId, promptTokensEstimate: promptEstimate(messages), now: Date.now() });
    void run(variantId, requestId, activeChat, messages);
  }, [activeChat, busy, dispatch, run]);

  const stop = useCallback(() => inflight.current?.controller.abort(), []);

  return { send, rerun, stop, streaming };
}
