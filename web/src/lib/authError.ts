export const AUTH_ERROR_COPY: Record<string, string> = {
  state_mismatch: "Sign-in didn't complete. Try again.",
  login_failed: "Sign-in didn't complete. Try again.",
  no_organization: "Your account isn't in an organization yet. Ask an admin to invite you.",
  idp_unavailable: "Sign-in service is unavailable. Try again in a moment.",
};

/** Copy for an `?auth_error=` value; null when absent. Unknown codes (incl. prototype names) fall back to login_failed. */
export function authErrorCopy(code: string | null): string | null {
  if (code === null) return null;
  return Object.hasOwn(AUTH_ERROR_COPY, code) ? AUTH_ERROR_COPY[code] : AUTH_ERROR_COPY.login_failed;
}
