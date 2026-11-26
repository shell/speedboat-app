import { newChat, type Chat, type PlaygroundState } from "./types";

export const STORAGE_KEY = "speedboat.playground";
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

function isChat(c: unknown): c is Chat {
  if (!c || typeof c !== "object") return false;
  const o = c as Record<string, unknown>;
  return typeof o.id === "string" && Array.isArray(o.turns) && typeof o.updatedAt === "number" && typeof o.params === "object" && o.params !== null;
}

function fresh(init: { newId: () => string; now: number }): PlaygroundState {
  const c = newChat(init.newId(), init.now);
  return { chats: [c], activeChatId: c.id };
}

export function loadState(raw: string | null, init: { newId: () => string; now: number }): PlaygroundState {
  if (raw === null) return fresh(init);
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return fresh(init);
  }
  const p = parsed as { version?: unknown; state?: { chats?: unknown; activeChatId?: unknown } } | null;
  if (!p || p.version !== SCHEMA_VERSION || !p.state || !Array.isArray(p.state.chats)) return fresh(init);

  const chats = capChats(p.state.chats.filter(isChat)).map((c) => ({
    ...c,
    turns: c.turns.map((t) => ({
      ...t,
      variants: t.variants.map((v) => (v.status === "streaming" ? { ...v, status: "stopped" as const } : v)),
    })),
  }));
  if (chats.length === 0) return fresh(init);
  const wanted = p.state.activeChatId;
  const activeChatId =
    typeof wanted === "string" && chats.some((c) => c.id === wanted)
      ? wanted
      : [...chats].sort((a, b) => b.updatedAt - a.updatedAt)[0].id;
  return { chats, activeChatId };
}

export function safeWrite(storage: Pick<Storage, "setItem">, key: string, value: string): boolean {
  try {
    storage.setItem(key, value);
    return true;
  } catch {
    return false;
  }
}
