import type { ChatMessage, ChatRequestBody } from "./api";
import type { Params } from "../state/types";
import { estimateTokens } from "./cost";

export const MAX_STOP = 4;

/** Comma-separated stop sequences → trimmed, non-empty, at most MAX_STOP. */
export function parseStop(text: string): string[] {
  return text
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean)
    .slice(0, MAX_STOP);
}

/** How many non-empty entries the user typed (to warn when some are dropped). */
export function countStop(text: string): number {
  return text.split(",").filter((s) => s.trim()).length;
}

/** Seed field: blank → null, whole number → number, anything else → undefined (invalid). */
export function parseSeed(text: string): number | null | undefined {
  const t = text.trim();
  if (t === "") return null;
  const n = Number(t);
  return Number.isSafeInteger(n) ? n : undefined;
}

export function requestBody(model: string, params: Params, messages: ChatMessage[]): ChatRequestBody {
  const body: ChatRequestBody = {
    model,
    messages,
    temperature: params.temperature,
    top_p: params.top_p,
    max_tokens: params.max_tokens,
  };
  if (params.stop.length > 0) body.stop = [...params.stop];
  if (params.seed !== null) body.seed = params.seed;
  return body;
}

export function promptEstimate(messages: ChatMessage[]): number {
  return messages.reduce((sum, m) => sum + estimateTokens(m.content), 0);
}
