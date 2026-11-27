import type { ApiErrorShape } from "./api";

const COPY: Record<string, string> = {
  rate_limited: "Rate limited by Parasail. Wait a moment, then retry.",
  upstream_unavailable: "Parasail is having trouble right now. Retry?",
  upstream_unreachable: "Couldn't reach Parasail. Retry?",
  unauthenticated: "Your session ended. Sign in again.",
  forbidden: "You don't have permission to do that.",
  org_key_missing: "Your organization hasn't added a Parasail API key yet.",
  org_key_rejected: "Parasail rejected your organization's API key. An admin needs to replace it.",
  model_not_available: "Your organization's key can't use this model. Pick another model.",
  auth_unavailable: "Sign-in service is unavailable. Retry in a moment.",
  model_not_found: "This model isn't available. Pick another model.",
  upstream_dropped: "The response was cut off upstream. The partial text is kept above.",
  stream_interrupted: "Lost the connection mid-response. The partial text is kept above.",
  app_unreachable: "Couldn't reach the playground server. Retry?",
  not_found: "Parasail returned 404 for this request. Pick another model or retry later.",
  request_too_large: "This chat is too long to send. Start a new chat or shorten the conversation.",
};

export function errorCopy(e: ApiErrorShape): string {
  if (e.type === "invalid_request") return `The request was rejected: ${e.message}`;
  return COPY[e.type] ?? e.message;
}
