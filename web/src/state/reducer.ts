import { DEFAULT_TITLE, newChat, type Action, type Chat, type PlaygroundState, type Variant } from "./types";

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

export function reducer(state: PlaygroundState, action: Action): PlaygroundState {
  const active = state.activeChatId;
  switch (action.type) {
    case "chat/new":
      return { chats: [newChat(action.id, action.now, action.model), ...state.chats], activeChatId: action.id };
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
    case "variant/finish":
      return mapVariant(state, action.variantId, (v) => ({
        ...v,
        status: action.status,
        error: action.status === "error" ? (action.error ?? null) : null,
      }));
  }
}
