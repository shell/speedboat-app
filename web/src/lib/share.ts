import { DEFAULT_PARAMS, type Chat, type Params } from "../state/types";

export type SharePayload = {
  v: 1;
  model: string;
  params: Params;
  system: string;
  messages: { role: "user" | "assistant"; content: string }[];
  draft?: string;
};

export const MAX_SHARE_URL_LENGTH = 8000;
export const MAX_SHARE_INPUT_LENGTH = 2 * MAX_SHARE_URL_LENGTH;
export const MAX_DECODED_BYTES = 1024 * 1024;

/** Runs bytes through a (de)compression stream; throws if the output would exceed `maxOut`. */
async function pipe(bytes: Uint8Array, stream: CompressionStream | DecompressionStream, maxOut = Infinity): Promise<Uint8Array> {
  const writer = stream.writable.getWriter();
  // Errors surface on the readable side; avoid an unhandled rejection from the writer too.
  writer.write(bytes as BufferSource).catch(() => {});
  writer.close().catch(() => {});
  const reader = stream.readable.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.length;
    if (total > maxOut) {
      await reader.cancel().catch(() => {});
      throw new Error("output too large");
    }
    chunks.push(value);
  }
  const out = new Uint8Array(total);
  let at = 0;
  for (const c of chunks) {
    out.set(c, at);
    at += c.length;
  }
  return out;
}

function toBase64Url(bytes: Uint8Array): string {
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function fromBase64Url(s: string): Uint8Array {
  if (!/^[A-Za-z0-9_-]+$/.test(s)) throw new Error("bad base64url");
  const bin = atob(s.replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(bin, (c) => c.charCodeAt(0));
}

export async function encodeShare(p: SharePayload): Promise<string> {
  const json = new TextEncoder().encode(JSON.stringify(p));
  return toBase64Url(await pipe(json, new CompressionStream("deflate-raw")));
}

const isObj = (x: unknown): x is Record<string, unknown> => typeof x === "object" && x !== null && !Array.isArray(x);

function parseParams(p: unknown): Params | null {
  if (!isObj(p)) return null;
  const { temperature, top_p, max_tokens, stop, seed } = p;
  if (typeof temperature !== "number" || typeof top_p !== "number" || typeof max_tokens !== "number") return null;
  if (!Array.isArray(stop) || !stop.every((s) => typeof s === "string")) return null;
  if (seed !== null && typeof seed !== "number") return null;
  return { ...DEFAULT_PARAMS, temperature, top_p, max_tokens, stop: [...stop], seed };
}

function validate(x: unknown): SharePayload | null {
  if (!isObj(x) || x.v !== 1) return null;
  if (typeof x.model !== "string" || typeof x.system !== "string") return null;
  if (x.draft !== undefined && typeof x.draft !== "string") return null;
  const params = parseParams(x.params);
  if (!params || !Array.isArray(x.messages)) return null;
  const messages: SharePayload["messages"] = [];
  for (const m of x.messages) {
    if (!isObj(m) || (m.role !== "user" && m.role !== "assistant") || typeof m.content !== "string") return null;
    messages.push({ role: m.role, content: m.content });
  }
  const out: SharePayload = { v: 1, model: x.model, params, system: x.system, messages };
  if (x.draft !== undefined) out.draft = x.draft;
  return out;
}

export async function decodeShare(s: string): Promise<SharePayload | null> {
  try {
    if (s.length > MAX_SHARE_INPUT_LENGTH) return null;
    const bytes = await pipe(fromBase64Url(s), new DecompressionStream("deflate-raw"), MAX_DECODED_BYTES);
    return validate(JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes)));
  } catch {
    return null;
  }
}

export function payloadFromChat(chat: Chat): SharePayload {
  const messages: SharePayload["messages"] = [];
  for (const t of chat.turns) {
    messages.push({ role: "user", content: t.user });
    const content = t.variants[t.activeIdx]?.content ?? "";
    if (content !== "") messages.push({ role: "assistant", content });
  }
  return {
    v: 1,
    model: chat.model,
    params: { ...chat.params, stop: [...chat.params.stop] },
    system: chat.systemPrompt,
    messages,
    draft: chat.draft,
  };
}

export function startingStateOnly(p: SharePayload): SharePayload {
  const first = p.messages.find((m) => m.role === "user");
  return { ...p, messages: [], draft: first ? first.content : (p.draft ?? "") };
}

export function shareUrl(encoded: string): string {
  return `${window.location.origin}${window.location.pathname}#s=${encoded}`;
}
