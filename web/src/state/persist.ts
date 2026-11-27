import { DEFAULT_PARAMS, newChat, type Chat, type Params, type PlaygroundState, type Turn, type Variant } from "./types";

export const LEGACY_STORAGE_KEY = "speedboat.playground";
export const storageKeyFor = (userId: string): string => `speedboat.playground.${userId}`;

/** Remove the pre-auth shared history key. Never touches per-user keys. */
export function dropLegacy(storage: Pick<Storage, "removeItem">): void {
  try {
    storage.removeItem(LEGACY_STORAGE_KEY);
  } catch {
    // blocked storage
  }
}
export const SCHEMA_VERSION = 1;
export const MAX_CHATS = 50;

function capChats(chats: Chat[]): Chat[] {
  if (chats.length <= MAX_CHATS) return chats;
  const keep = new Set(
    [...chats].sort((a, b) => b.updatedAt - a.updatedAt).slice(0, MAX_CHATS),
  );
  return chats.filter((c) => keep.has(c));
}

export function serializeState(s: PlaygroundState): string {
  return JSON.stringify({ version: SCHEMA_VERSION, state: { ...s, chats: capChats(s.chats) } });
}

const isObj = (x: unknown): x is Record<string, unknown> => typeof x === "object" && x !== null && !Array.isArray(x);
const isNumOrNull = (x: unknown) => x === null || typeof x === "number";
const META_NUM_KEYS = ["ttftMs", "durationMs", "promptTokens", "completionTokens", "costUsd"];
const STATUSES = ["streaming", "done", "stopped", "error"];

function normParams(p: unknown): Params | null {
  if (!isObj(p)) return null;
  const params = { ...DEFAULT_PARAMS, ...p } as Params;
  if (!Array.isArray(params.stop) || !params.stop.every((s) => typeof s === "string")) params.stop = [];
  if (typeof params.temperature !== "number" || typeof params.top_p !== "number" || typeof params.max_tokens !== "number") return null;
  if (!isNumOrNull(params.seed)) return null;
  return params;
}

function parseVariant(v: unknown): Variant | null {
  if (!isObj(v)) return null;
  const params = normParams(v.params);
  const m = v.meta;
  if (
    !params ||
    typeof v.id !== "string" || typeof v.model !== "string" || typeof v.systemPrompt !== "string" ||
    typeof v.content !== "string" || typeof v.createdAt !== "number" ||
    typeof v.status !== "string" || !STATUSES.includes(v.status) ||
    !(v.error === null || isObj(v.error)) ||
    !isObj(m) || typeof m.requestId !== "string" || typeof m.promptTokensEstimate !== "number" ||
    !META_NUM_KEYS.every((k) => isNumOrNull(m[k]))
  ) return null;
  const status = v.status === "streaming" ? "stopped" : (v.status as Variant["status"]);
  return { ...(v as unknown as Variant), params, status };
}

function parseChat(c: unknown): Chat | null {
  if (!isObj(c)) return null;
  const params = normParams(c.params);
  if (
    !params || !Array.isArray(c.turns) ||
    typeof c.id !== "string" || typeof c.title !== "string" || typeof c.model !== "string" ||
    typeof c.systemPrompt !== "string" || typeof c.draft !== "string" ||
    typeof c.createdAt !== "number" || typeof c.updatedAt !== "number"
  ) return null;
  const turns: Turn[] = [];
  for (const t of c.turns) {
    if (!isObj(t) || typeof t.id !== "string" || typeof t.user !== "string" || !Array.isArray(t.variants)) return null;
    const variants = t.variants.map(parseVariant);
    if (variants.length === 0 || variants.some((v) => v === null)) return null;
    const idx = typeof t.activeIdx === "number" && Number.isFinite(t.activeIdx) ? Math.trunc(t.activeIdx) : 0;
    turns.push({ id: t.id, user: t.user, variants: variants as Variant[], activeIdx: Math.max(0, Math.min(idx, variants.length - 1)) });
  }
  return { ...(c as unknown as Chat), params, turns };
}

function fresh(init: { newId: () => string; now: number }): PlaygroundState {
  const c = newChat(init.newId(), init.now);
  return { chats: [c], activeChatId: c.id };
}

/** Parse a stored value; null when it is missing, corrupt, another version, or has no valid chats. */
export function parsePersisted(raw: string): PlaygroundState | null {
  try {
    const p = JSON.parse(raw) as { version?: unknown; state?: { chats?: unknown; activeChatId?: unknown } } | null;
    if (!p || p.version !== SCHEMA_VERSION || !isObj(p.state) || !Array.isArray(p.state.chats)) return null;
    const parsed = p.state.chats.map(parseChat).filter((c): c is Chat => c !== null);
    const chats = capChats(parsed);
    if (chats.length === 0) return null;
    return { chats, activeChatId: pickActive(chats, p.state.activeChatId) };
  } catch {
    return null;
  }
}

function pickActive(chats: Chat[], wanted: unknown): string {
  return typeof wanted === "string" && chats.some((c) => c.id === wanted)
    ? wanted
    : [...chats].sort((a, b) => b.updatedAt - a.updatedAt)[0].id;
}

export function loadState(raw: string | null, init: { newId: () => string; now: number }): PlaygroundState {
  return (raw === null ? null : parsePersisted(raw)) ?? fresh(init);
}

export function safeWrite(storage: Pick<Storage, "setItem">, key: string, value: string): boolean {
  try {
    storage.setItem(key, value);
    return true;
  } catch {
    return false;
  }
}
