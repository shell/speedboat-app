export const SHARE_HASH_KEY = "speedboat.pendingHash";

export function SignIn({ error }: { error?: string | null }) {
  const go = () => {
    // The IdP round trip returns to "/" and drops the hash; keep a share link across it.
    try {
      if (/^#s=/.test(window.location.hash)) sessionStorage.setItem(SHARE_HASH_KEY, window.location.hash);
    } catch {
      // blocked storage: the share link is simply lost
    }
    window.location.assign("/api/auth/login");
  };
  return (
    <div className="signin">
      <div className="signin-card">
        <h1 className="signin-title">Parasail Playground</h1>
        <p className="signin-sub">Sign in to continue.</p>
        {error && (
          <p className="signin-error" role="alert">
            {error}
          </p>
        )}
        <button type="button" className="btn btn-primary" onClick={go}>
          Sign in
        </button>
      </div>
    </div>
  );
}
