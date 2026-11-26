import { useCallback, useEffect, useRef, useState } from "react";

export type CopyState = "idle" | "copied" | "failed";

/** Clipboard write with a transient "copied"/"failed" state that resets after `ms`. */
export function useCopy(ms = 1500): [CopyState, (text: string) => void] {
  const [state, setState] = useState<CopyState>("idle");
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  useEffect(() => () => clearTimeout(timer.current), []);

  const copy = useCallback(
    (text: string) => {
      const settle = (s: CopyState) => {
        setState(s);
        clearTimeout(timer.current);
        timer.current = setTimeout(() => setState("idle"), ms);
      };
      if (!navigator.clipboard) return settle("failed");
      navigator.clipboard.writeText(text).then(() => settle("copied"), () => settle("failed"));
    },
    [ms],
  );

  return [state, copy];
}
