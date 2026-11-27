import type { ApiErrorShape } from "../lib/api";
import type { SharePayload } from "../lib/share";

export type Params = { temperature: number; top_p: number; max_tokens: number; stop: string[]; seed: number | null };
export const DEFAULT_PARAMS: Params = { temperature: 0.7, top_p: 1, max_tokens: 512, stop: [], seed: null };

export type VariantStatus = "streaming" | "done" | "stopped" | "error";
export type VariantMeta = {
  requestId: string;
  promptTokensEstimate: number;
  ttftMs: number | null;
  durationMs: number | null;
  promptTokens: number | null;
  completionTokens: number | null;
  costUsd: number | null;
};
export type Variant = {
  id: string;
  model: string;
  params: Params;
  systemPrompt: string;
  content: string;
  status: VariantStatus;
  error: ApiErrorShape | null;
  meta: VariantMeta;
  createdAt: number;
};
export type Turn = { id: string; user: string; variants: Variant[]; activeIdx: number };
export type Chat = {
  id: string;
  title: string;
  model: string;
  params: Params;
  systemPrompt: string;
  draft: string;
  turns: Turn[];
  createdAt: number;
  updatedAt: number;
};
export type PlaygroundState = { chats: Chat[]; activeChatId: string | null };

export const DEFAULT_TITLE = "New chat";

export function newChat(id: string, now: number, model = ""): Chat {
  return {
    id,
    title: DEFAULT_TITLE,
    model,
    params: { ...DEFAULT_PARAMS, stop: [] },
    systemPrompt: "",
    draft: "",
    turns: [],
    createdAt: now,
    updatedAt: now,
  };
}

export type Action =
  | { type: "chat/new"; id: string; now: number; model?: string }
  | { type: "chat/importShared"; id: string; payload: SharePayload; now: number }
  | { type: "chat/select"; id: string }
  | { type: "chat/delete"; id: string }
  | { type: "chat/setModel"; model: string }
  | { type: "chat/setParams"; params: Partial<Params> }
  | { type: "chat/setSystemPrompt"; text: string }
  | { type: "chat/setDraft"; text: string }
  | { type: "turn/send"; turnId: string; variantId: string; user: string; requestId: string; promptTokensEstimate: number; now: number }
  | { type: "turn/rerun"; variantId: string; requestId: string; promptTokensEstimate: number; now: number }
  | { type: "turn/setActive"; turnId: string; idx: number }
  | { type: "variant/delta"; variantId: string; text: string }
  | { type: "variant/meta"; variantId: string; meta: Partial<VariantMeta> }
  | { type: "variant/finish"; variantId: string; status: "done" | "stopped" | "error"; error?: ApiErrorShape; now?: number }
  | { type: "state/merge"; incoming: PlaygroundState };
