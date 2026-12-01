import { useRef } from "react";
import App from "../App";
import { useMe } from "../hooks/useMe";
import { logout } from "../lib/api";
import { dropLegacy, storageKeyFor } from "../state/persist";
import { PlaygroundProvider } from "../state/PlaygroundContext";
import { SignIn } from "./SignIn";

function dropLegacyHistory(): void {
  try {
    dropLegacy(window.localStorage);
  } catch {
    // blocked storage
  }
}

export function AuthGate() {
  const legacyDropped = useRef(false);
  const s = useMe((_me) => {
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
  if (s.status === "out") return <SignIn onSignedIn={s.signIn} />;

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
