import { useCallback, useEffect, useState } from "react";
import { ApiError, fetchModels, toShape, type ApiErrorShape, type Model } from "../lib/api";
import { chatModels } from "../lib/models";
import { usePlayground } from "../state/PlaygroundContext";

type ModelsState = { status: "loading" | "ready" | "error"; models: Model[]; error: ApiErrorShape | null };

export function useModels(): ModelsState & { retry(): void } {
  const { activeChat, dispatch } = usePlayground();
  const [s, setS] = useState<ModelsState>({ status: "loading", models: [], error: null });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const ac = new AbortController();
    fetchModels({ signal: ac.signal }).then(
      (all) => setS({ status: "ready", models: chatModels(all), error: null }),
      (e: unknown) => {
        if (ac.signal.aborted) return;
        const error: ApiErrorShape =
          e instanceof ApiError
            ? toShape(e)
            : { type: "app_unreachable", code: 0, message: "Could not load models", requestId: "", retryable: true };
        setS({ status: "error", models: [], error });
      },
    );
    return () => ac.abort();
  }, [attempt]);

  useEffect(() => {
    if (s.status === "ready" && s.models.length > 0 && activeChat.model === "") {
      dispatch({ type: "chat/setModel", model: s.models[0].id });
    }
  }, [s, activeChat.id, activeChat.model, dispatch]);

  const retry = useCallback(() => {
    setS({ status: "loading", models: [], error: null });
    setAttempt((a) => a + 1);
  }, []);

  return { ...s, retry };
}
