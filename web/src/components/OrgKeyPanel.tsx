import { useEffect, useId, useRef, useState, type RefObject } from "react";
import { ApiError, getOrgKey, putOrgKey, revokeOrgKey, type KeyMeta, type Me } from "../lib/api";

type Props = {
  me: Me;
  open: boolean;
  onClose(): void;
  /** Focus returns here on close. */
  triggerRef: RefObject<HTMLButtonElement | null>;
  /** Called after a successful save or revoke so the model list reloads. */
  onChanged(): void;
};

type Load = { status: "loading" } | { status: "ready"; key: KeyMeta | null } | { status: "error"; message: string };

function errMessage(e: unknown): string {
  return e instanceof ApiError ? e.message : "Something went wrong. Try again.";
}

function describe(k: KeyMeta): string {
  const date = new Date(k.created_at);
  const when = Number.isNaN(date.getTime()) ? "" : ` · ${date.toLocaleDateString()}`;
  const by = k.created_by_email ? ` · added by ${k.created_by_email}` : "";
  return `${k.prefix}…${k.last_four}${by}${when}`;
}

export function OrgKeyPanel({ me, open, onClose, triggerRef, onChanged }: Props) {
  const root = useRef<HTMLDivElement>(null);
  const panelId = useId();
  const ids = { name: useId(), secret: useId() };
  const nameRef = useRef<HTMLInputElement>(null);
  // The secret lives only in the DOM input; it is read on submit and cleared, never held in state.
  const secretRef = useRef<HTMLInputElement>(null);
  const [load, setLoad] = useState<Load>({ status: "loading" });
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const inflight = useRef(false);
  const isAdmin = me.role === "admin";

  const close = () => {
    if (secretRef.current) secretRef.current.value = "";
    setConfirming(false);
    setFormError(null);
    onClose();
    triggerRef.current?.focus();
  };
  const closeRef = useRef(close);
  closeRef.current = close;

  useEffect(() => {
    if (!open) return;
    const ac = new AbortController();
    // Keep any previously loaded status on screen while refreshing, so the form never unmounts under the user.
    setLoad((l) => (l.status === "ready" ? l : { status: "loading" }));
    setFormError(null);
    setConfirming(false);
    getOrgKey().then(
      (key) => !ac.signal.aborted && setLoad({ status: "ready", key }),
      (e: unknown) => !ac.signal.aborted && setLoad({ status: "error", message: errMessage(e) }),
    );
    return () => ac.abort();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node;
      if (!root.current?.contains(t) && !triggerRef.current?.contains(t)) {
        if (secretRef.current) secretRef.current.value = "";
        onClose();
      }
    };
    // Window capture phase: runs before App's document-level Esc-to-stop-stream handler and
    // stopImmediatePropagation keeps it from firing, so Esc closes only the panel. Also works
    // when a disabled button dropped focus to <body>.
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        e.stopImmediatePropagation();
        closeRef.current();
      }
    };
    document.addEventListener("pointerdown", onDown);
    window.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("pointerdown", onDown);
      window.removeEventListener("keydown", onKey, true);
    };
  }, [open, onClose, triggerRef]);

  useEffect(() => {
    if (open && load.status === "ready") (nameRef.current ?? root.current)?.focus();
  }, [open, load.status]);

  if (!open) return null;

  const key = load.status === "ready" ? load.key : null;

  const save = async (form: HTMLFormElement) => {
    const name = nameRef.current?.value.trim() ?? "";
    const secret = secretRef.current?.value.trim() ?? "";
    if (!name || !secret) {
      setFormError("Enter a name and a key.");
      return;
    }
    if (inflight.current) return;
    inflight.current = true;
    setBusy(true);
    setFormError(null);
    try {
      const saved = await putOrgKey(name, secret);
      if (secretRef.current) secretRef.current.value = "";
      form.reset();
      setLoad({ status: "ready", key: saved });
      nameRef.current?.focus();
      onChanged();
    } catch (e) {
      setFormError(errMessage(e));
    } finally {
      inflight.current = false;
      setBusy(false);
    }
  };

  const revoke = async () => {
    if (inflight.current) return;
    inflight.current = true;
    setBusy(true);
    setFormError(null);
    try {
      await revokeOrgKey();
      setLoad({ status: "ready", key: null });
      setConfirming(false);
      onChanged();
    } catch (e) {
      setFormError(errMessage(e));
    } finally {
      inflight.current = false;
      setBusy(false);
    }
  };

  return (
    <div
      id={panelId}
      ref={root}
      className="key-panel"
      role="dialog"
      aria-label="Organization API key"
      tabIndex={-1}
    >
      <h2 className="key-panel-title">{me.org.name} API key</h2>
      {load.status === "loading" && <p className="help" role="status">Loading…</p>}
      {load.status === "error" && <p className="help help-error">{load.message}</p>}
      {load.status === "ready" && (
        <div className="key-status" aria-live="polite">
          {key ? (
            <>
              <strong>{key.name}</strong>
              <code className="key-meta">{describe(key)}</code>
            </>
          ) : (
            <span>No key yet</span>
          )}
        </div>
      )}
      {load.status === "ready" && !isAdmin && <p className="help">Ask an admin to change it.</p>}
      {load.status === "ready" && isAdmin && (
        <form
          className="key-form"
          onSubmit={(e) => {
            e.preventDefault();
            void save(e.currentTarget);
          }}
        >
          <p className="field-label">{key ? "Replace key" : "Add key"}</p>
          <div className="field">
            <label className="field-label" htmlFor={ids.name}>
              Name
            </label>
            <input ref={nameRef} id={ids.name} className="input input-compact" type="text" autoComplete="off" maxLength={80} />
          </div>
          <div className="field">
            <label className="field-label" htmlFor={ids.secret}>
              Secret
            </label>
            <input
              ref={secretRef}
              id={ids.secret}
              className="input input-compact mono"
              type="password"
              autoComplete="off"
              spellCheck={false}
              placeholder="psk-…"
            />
          </div>
          {formError && (
            <p className="help help-error" role="alert">
              {formError}
            </p>
          )}
          <div className="key-actions">
            <button type="submit" className="btn btn-primary btn-compact" disabled={busy}>
              {busy ? "Saving…" : key ? "Replace key" : "Add key"}
            </button>
            {key &&
              (confirming ? (
                <span className="key-confirm">
                  <span className="help">Revoke this key?</span>
                  <button type="button" className="btn btn-secondary btn-compact" disabled={busy} onClick={() => void revoke()}>
                    Confirm revoke
                  </button>
                  <button type="button" className="btn btn-ghost btn-compact" disabled={busy} onClick={() => setConfirming(false)}>
                    Cancel
                  </button>
                </span>
              ) : (
                <button type="button" className="btn btn-ghost btn-compact" disabled={busy} onClick={() => setConfirming(true)}>
                  Revoke
                </button>
              ))}
          </div>
        </form>
      )}
    </div>
  );
}
