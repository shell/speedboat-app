import { useId, useState, type FormEvent } from "react";
import { ApiError, login, type Me } from "../lib/api";

// Seeded by the migrate step (DEV_SEED); the password is in the README.
const DEMO_ACCOUNTS = ["alice@acme.test", "bob@acme.test", "carol@globex.test", "nora@none.test"];

export function SignIn({ onSignedIn }: { onSignedIn(me: Me): void }) {
  const ids = { email: useId(), password: useId() };
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (busy) return;
    const form = new FormData(e.currentTarget);
    const email = String(form.get("email") ?? "").trim();
    const password = String(form.get("password") ?? "");
    if (!email || !password) return setError("Enter your email and password.");
    setBusy(true);
    setError(null);
    try {
      onSignedIn(await login(email, password));
    } catch (err) {
      setError(err instanceof ApiError && err.code !== 0 ? err.message : "Could not reach the server. Try again.");
      setBusy(false);
    }
  };

  return (
    <div className="signin">
      <form className="signin-card" onSubmit={(e) => void submit(e)} noValidate>
        <h1 className="signin-title">Parasail Playground</h1>
        <p className="signin-sub">Sign in to continue.</p>
        <div className="field">
          <label className="field-label" htmlFor={ids.email}>
            Email
          </label>
          <input id={ids.email} name="email" className="input" type="email" autoComplete="username" autoFocus required />
        </div>
        <div className="field">
          <label className="field-label" htmlFor={ids.password}>
            Password
          </label>
          <input id={ids.password} name="password" className="input" type="password" autoComplete="current-password" required />
        </div>
        {error && (
          <p className="signin-error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" className="btn btn-primary" disabled={busy}>
          {busy ? "Signing in…" : "Sign in"}
        </button>
        <p className="signin-hint">Demo accounts: {DEMO_ACCOUNTS.join(", ")}</p>
      </form>
    </div>
  );
}
