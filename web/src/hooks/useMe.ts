import { useCallback, useEffect, useState } from "react";
import { fetchMe, setUnauthenticatedHandler, type Me } from "../lib/api";

export type MeState = { status: "loading" } | { status: "in"; me: Me } | { status: "out" } | { status: "error" };

/** Resolves the session once on mount; any later `unauthenticated` API error flips back to signed out. */
export function useMe(onSignedIn: (me: Me) => void): MeState & { signIn(me: Me): void; signOut(): void; retry(): void } {
  const [s, setS] = useState<MeState>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const ac = new AbortController();
    fetchMe({ signal: ac.signal }).then(
      (me) => {
        if (ac.signal.aborted) return;
        if (me) onSignedIn(me);
        setS(me ? { status: "in", me } : { status: "out" });
      },
      () => {
        if (!ac.signal.aborted) setS({ status: "error" });
      },
    );
    return () => ac.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [attempt]);

  useEffect(() => {
    setUnauthenticatedHandler(() => setS({ status: "out" }));
    return () => setUnauthenticatedHandler(() => {});
  }, []);

  const signIn = useCallback(
    (me: Me) => {
      onSignedIn(me);
      setS({ status: "in", me });
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [],
  );
  const signOut = useCallback(() => setS({ status: "out" }), []);
  const retry = useCallback(() => {
    setS({ status: "loading" });
    setAttempt((a) => a + 1);
  }, []);
  return { ...s, signIn, signOut, retry };
}
