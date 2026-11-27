import { useEffect, useRef, useState } from "react";
import App from "../App";
import { useMe } from "../hooks/useMe";
import { logout } from "../lib/api";
import { dropLegacy, storageKeyFor } from "../state/persist";
import { PlaygroundProvider } from "../state/PlaygroundContext";
import { AUTH_ERROR_COPY, SHARE_HASH_KEY, SignIn } from "./SignIn";

function takeAuthError(): string | null {
  const url = new URL(window.location.href);
  const code = url.searchParams.get("auth_error");
  if (code === null) return null;
  url.searchParams.delete("auth_error");
  history.replaceState(null, "", url.pathname + url.search + url.hash);
  return AUTH_ERROR_COPY[code] ?? AUTH_ERROR_COPY.login_failed;
}

function restoreShareHash(): void {
  try {
    const h = sessionStorage.getItem(SHARE_HASH_KEY);
    if (h === null) return;
    sessionStorage.removeItem(SHARE_HASH_KEY);
    if (/^#s=/.test(h) && !window.location.hash) window.location.hash = h;
  } catch {
    // blocked storage
  }
}

function dropLegacyHistory(): void {
  try {
    dropLegacy(window.localStorage);
  } catch {
    // blocked storage
  }
}

export function AuthGate() {
  const [authError] = useState(takeAuthError);
  const legacyDropped = useRef(false);
  const s = useMe((_me) => {
    restoreShareHash();
    if (!legacyDropped.current) {
      legacyDropped.current = true;
      dropLegacyHistory();
    }
  });

  if (s.status === "loading") return null;
  if (s.status === "error") {
    return (
      <div className="signin">
        <div className="signin-card">
          <p className="signin-error" role="alert">
            Could not reach the server.
          </p>
          <button type="button" className="btn btn-secondary" onClick={s.retry}>
            Retry
          </button>
        </div>
      </div>
    );
  }
  if (s.status === "out") return <SignIn error={authError} />;

  const onSignOut = () => {
    // Drop to SignIn even if logout fails: the user asked to leave.
    void logout().catch(() => {}).finally(s.signOut);
  };
  return (
    <PlaygroundProvider key={s.me.user.id} storageKey={storageKeyFor(s.me.user.id)}>
      <App me={s.me} onSignOut={onSignOut} />
    </PlaygroundProvider>
  );
}
