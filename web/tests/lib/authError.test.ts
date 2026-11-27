import { expect, test } from "vitest";
import { authErrorCopy } from "../../src/lib/authError";

const FAILED = "Sign-in didn't complete. Try again.";

test("known codes", () => {
  expect(authErrorCopy("state_mismatch")).toBe(FAILED);
  expect(authErrorCopy("login_failed")).toBe(FAILED);
  expect(authErrorCopy("no_organization")).toBe("Your account isn't in an organization yet. Ask an admin to invite you.");
  expect(authErrorCopy("idp_unavailable")).toBe("Sign-in service is unavailable. Try again in a moment.");
  expect(authErrorCopy(null)).toBeNull();
});

test("unknown and prototype-named codes fall back to login_failed", () => {
  for (const c of ["nope", "__proto__", "constructor", "toString", "hasOwnProperty"]) expect(authErrorCopy(c)).toBe(FAILED);
});
