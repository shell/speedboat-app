import { useCallback, useEffect, useRef, useState } from "react";
import { errorCopy } from "../lib/errorCopy";
import { pickFollowUp, randomPauseMs, sleep } from "../lib/simulate";
import type { RunResult } from "./useRunner";

/** Pause with the picked text in the composer before sending, so the "paste" is visible. */
const PASTE_MS = 400;

type Deps = {
  send(text: string): Promise<RunResult | null>;
  stopRun(): void;
  /** The active chat's latest reply ("" when there is none). */
  lastReply(): string;
  setDraft(text: string): void;
  /** Why the simulation ended on its own; not called when the user stops it. */
  onEnd(reason: string): void;
};

const isAbort = (e: unknown) => e instanceof DOMException && e.name === "AbortError";

/**
 * "Simulate user activity": loop pick a follow-up from the last reply -> paste it -> send ->
 * wait for the response -> pause 1-7s. Retryable errors (429, 503 from the fault panel) keep it going,
 * so it also drives error traffic for the dashboards. It ends when the user stops it (or presses
 * Stop on a response), on a non-retryable error, or when a message cannot be sent.
 */
export function useSimulation(deps: Deps) {
  // The loop outlives renders; it always reads the latest send/chat through this ref.
  const depsRef = useRef(deps);
  depsRef.current = deps;
  const loop = useRef<AbortController | null>(null);
  const [running, setRunning] = useState(false);

  const stop = useCallback(() => {
    if (!loop.current) return;
    loop.current.abort();
    loop.current = null;
    setRunning(false);
    depsRef.current.stopRun();
  }, []);

  const start = useCallback(() => {
    if (loop.current) return;
    const ac = new AbortController();
    loop.current = ac;
    setRunning(true);
    void (async () => {
      let reason: string | null = null;
      try {
        while (!ac.signal.aborted) {
          const text = pickFollowUp(depsRef.current.lastReply());
          depsRef.current.setDraft(text);
          await sleep(PASTE_MS, ac.signal);
          const result = await depsRef.current.send(text);
          if (ac.signal.aborted) break;
          if (result === null) {
            reason = "Simulation stopped: the message could not be sent.";
            break;
          }
          if (result.status === "stopped") break; // the user pressed Stop on the response
          if (result.status === "error" && !result.error.retryable) {
            reason = `Simulation stopped: ${errorCopy(result.error)}`;
            break;
          }
          await sleep(randomPauseMs(), ac.signal);
        }
      } catch (e) {
        if (!isAbort(e)) reason = "Simulation stopped after an unexpected error.";
      } finally {
        if (loop.current === ac) {
          loop.current = null;
          setRunning(false);
        }
        if (reason) depsRef.current.onEnd(reason);
      }
    })();
  }, []);

  // Leaving the page (sign-out, unmount) ends the loop; the runner aborts its own stream.
  useEffect(() => () => loop.current?.abort(), []);

  return { running, start, stop };
}
