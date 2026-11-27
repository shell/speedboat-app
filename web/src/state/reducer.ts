import type { SharePayload } from "../lib/share";
import { mergeStates } from "./persist";
import { DEFAULT_TITLE, newChat, type Action, type Chat, type PlaygroundState, type Turn, type Variant } from "./types";

function mapChat(s: PlaygroundState, id: string | null, f: (c: Chat) => Chat): PlaygroundState {
  return { ...s, chats: s.chats.map((c) => (c.id === id ? f(c) : c)) };
}

function mapVariant(s: PlaygroundState, variantId: string, f: (v: Variant) => Variant): PlaygroundState {
  return {
    ...s,
    chats: s.chats.map((c) => ({
      ...c,
      turns: c.turns.map((t) => ({ ...t, variants: t.variants.map((v) => (v.id === variantId ? f(v) : v)) })),
    })),
  };
}

function makeTitle(user: string): string {
  const t = user.trim();
  return t.length > 40 ? t.slice(0, 40) + "…" : t;
}

function snapshot(c: Chat, a: { variantId: string; requestId: string; promptTokensEstimate: number; now: number }): Variant {
  return {
    id: a.variantId,
    model: c.model,
    params: { ...c.params, stop: [...c.params.stop] },
    systemPrompt: c.systemPrompt,
    content: "",
    status: "streaming",
    error: null,
    meta: {
      requestId: a.requestId,
      promptTokensEstimate: a.promptTokensEstimate,
      ttftMs: null,
      durationMs: null,
      promptTokens: null,
      completionTokens: null,
      costUsd: null,
    },
    createdAt: a.now,
  };
}

function importChat(id: string, p: SharePayload, now: number): Chat {
  const turns: Turn[] = [];
  let draft = p.draft ?? "";
  for (let i = 0; i < p.messages.length; i++) {
    const m = p.messages[i];
    if (m.role !== "user") continue;
    const next = p.messages[i + 1];
    const reply = next?.role === "assistant" ? next.content : null;
    if (reply === null && i === p.messages.length - 1 && draft === "") {
      draft = m.content;
      continue;
    }
    const turnId = `${id}-t${turns.length}`;
    turns.push({ id: turnId, user: m.content, variants: [snapshotShared(`${turnId}-v0`, p, reply ?? "", now)], activeIdx: 0 });
  }
  return {
    ...newChat(id, now, p.model),
    title: turns[0] ? makeTitle(turns[0].user) || DEFAULT_TITLE : DEFAULT_TITLE,
    params: { ...p.params, stop: [...p.params.stop] },
    systemPrompt: p.system,
    draft,
    turns,
  };
}

function snapshotShared(id: string, p: SharePayload, content: string, now: number): Variant {
  return {
    id,
    model: p.model,
    params: { ...p.params, stop: [...p.params.stop] },
    systemPrompt: p.system,
    content,
    status: "done",
    error: null,
    meta: { requestId: "", promptTokensEstimate: 0, ttftMs: null, durationMs: null, promptTokens: null, completionTokens: null, costUsd: null },
    createdAt: now,
  };
}

export function reducer(state: PlaygroundState, action: Action): PlaygroundState {
  const active = state.activeChatId;
  switch (action.type) {
    case "chat/new":
      return { chats: [newChat(action.id, action.now, action.model), ...state.chats], activeChatId: action.id };
    case "chat/importShared":
      return { chats: [importChat(action.id, action.payload, action.now), ...state.chats], activeChatId: action.id };
    case "chat/select":
      return state.chats.some((c) => c.id === action.id) ? { ...state, activeChatId: action.id } : state;
    case "chat/delete": {
      const chats = state.chats.filter((c) => c.id !== action.id);
      if (action.id !== active) return { ...state, chats };
      const next = [...chats].sort((a, b) => b.updatedAt - a.updatedAt)[0];
      return { chats, activeChatId: next?.id ?? null };
    }
    case "chat/setModel":
      return mapChat(state, active, (c) => ({ ...c, model: action.model }));
    case "chat/setParams":
      return mapChat(state, active, (c) => ({ ...c, params: { ...c.params, ...action.params } }));
    case "chat/setSystemPrompt":
      return mapChat(state, active, (c) => ({ ...c, systemPrompt: action.text }));
    case "chat/setDraft":
      return mapChat(state, active, (c) => ({ ...c, draft: action.text }));
    case "turn/send":
      return mapChat(state, active, (c) => ({
        ...c,
        title: c.title === DEFAULT_TITLE ? makeTitle(action.user) || DEFAULT_TITLE : c.title,
        draft: "",
        updatedAt: action.now,
        turns: [...c.turns, { id: action.turnId, user: action.user, variants: [snapshot(c, action)], activeIdx: 0 }],
      }));
    case "turn/rerun":
      return mapChat(state, active, (c) => {
        const last = c.turns[c.turns.length - 1];
        if (!last) return c;
        const v = snapshot(c, action);
        const tail = last.variants[last.variants.length - 1];
        const replace = tail !== undefined && tail.status === "error" && tail.content === "";
        const variants = replace ? [...last.variants.slice(0, -1), v] : [...last.variants, v];
        const turn = { ...last, variants, activeIdx: variants.length - 1 };
        return { ...c, updatedAt: action.now, turns: [...c.turns.slice(0, -1), turn] };
      });
    case "turn/setActive":
      return mapChat(state, active, (c) => ({
        ...c,
        turns: c.turns.map((t) =>
          t.id === action.turnId
            ? { ...t, activeIdx: Math.max(0, Math.min(action.idx, t.variants.length - 1)) }
            : t,
        ),
      }));
    case "variant/delta":
      return mapVariant(state, action.variantId, (v) => ({ ...v, content: v.content + action.text }));
    case "variant/meta":
      return mapVariant(state, action.variantId, (v) => ({ ...v, meta: { ...v.meta, ...action.meta } }));
    case "variant/finish": {
      const next = mapVariant(state, action.variantId, (v) => ({
        ...v,
        status: action.status,
        error: action.status === "error" ? (action.error ?? null) : null,
      }));
      if (action.now === undefined) return next;
      // A finished answer is a real update: bump updatedAt so other tabs' merges take it.
      const now = action.now;
      const owns = (c: Chat) => c.turns.some((t) => t.variants.some((v) => v.id === action.variantId));
      return { ...next, chats: next.chats.map((c) => (owns(c) ? { ...c, updatedAt: now } : c)) };
    }
    case "state/merge":
      return mergeStates(state, action.incoming);
  }
}
