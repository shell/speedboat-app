import { describe, expect, test } from "vitest";
import { reducer } from "../../src/state/reducer";
import { newChat, type PlaygroundState } from "../../src/state/types";
import { loadState, serializeState } from "../../src/state/persist";
import type { SharePayload } from "../../src/lib/share";

const base = (): PlaygroundState => {
  const c = { ...newChat("a", 1, "m1"), systemPrompt: "sys" };
  return { chats: [c], activeChatId: "a" };
};
const send = (s: PlaygroundState, user = "hello", n = 1) =>
  reducer(s, { type: "turn/send", turnId: `t${n}`, variantId: `v${n}`, user, requestId: `r${n}`, promptTokensEstimate: 5, now: 10 + n });
const variantOf = (s: PlaygroundState, id: string) =>
  s.chats.flatMap((c) => c.turns.flatMap((t) => t.variants)).find((v) => v.id === id)!;

describe("reducer", () => {
  test("send snapshots settings, clears draft, titles chat", () => {
    let s = reducer(base(), { type: "chat/setDraft", text: "hello" });
    s = reducer(s, { type: "chat/setParams", params: { temperature: 0.2 } });
    s = send(s, "  " + "x".repeat(50) + "  ");
    const c = s.chats[0];
    expect(c.draft).toBe("");
    expect(c.title).toBe("x".repeat(40) + "…");
    expect(c.updatedAt).toBe(11);
    const v = c.turns[0].variants[0];
    expect(v).toMatchObject({ status: "streaming", model: "m1", systemPrompt: "sys", content: "", error: null, createdAt: 11 });
    expect(v.params.temperature).toBe(0.2);
    expect(v.meta).toEqual({ requestId: "r1", promptTokensEstimate: 5, ttftMs: null, durationMs: null, promptTokens: null, completionTokens: null, costUsd: null });
    s = send(s, "second", 2);
    expect(s.chats[0].title).toBe("x".repeat(40) + "…");
  });

  test("short title is not truncated", () => {
    expect(send(base(), "hi").chats[0].title).toBe("hi");
  });

  test("delta appends; finish sets status and error", () => {
    let s = send(base());
    s = reducer(s, { type: "variant/delta", variantId: "v1", text: "ab" });
    s = reducer(s, { type: "variant/delta", variantId: "v1", text: "cd" });
    s = reducer(s, { type: "variant/meta", variantId: "v1", meta: { ttftMs: 7 } });
    expect(variantOf(s, "v1").content).toBe("abcd");
    expect(variantOf(s, "v1").meta.ttftMs).toBe(7);
    expect(variantOf(s, "v1").meta.requestId).toBe("r1");
    const error = { type: "x", code: 500, message: "m", requestId: "r1", retryable: true };
    s = reducer(s, { type: "variant/finish", variantId: "v1", status: "error", error });
    expect(variantOf(s, "v1")).toMatchObject({ status: "error", error });
    expect(s.chats[0].updatedAt).toBe(11);
  });

  test("variant actions reach non-active chats", () => {
    let s = send(base());
    s = reducer(s, { type: "chat/new", id: "b", now: 50 });
    expect(s.activeChatId).toBe("b");
    s = reducer(s, { type: "variant/delta", variantId: "v1", text: "z" });
    s = reducer(s, { type: "variant/finish", variantId: "v1", status: "done" });
    expect(variantOf(s, "v1")).toMatchObject({ content: "z", status: "done" });
  });

  test("rerun appends a variant to the last turn and activates it", () => {
    let s = send(base());
    s = reducer(s, { type: "variant/delta", variantId: "v1", text: "ok" });
    s = reducer(s, { type: "variant/finish", variantId: "v1", status: "done" });
    s = reducer(s, { type: "chat/setModel", model: "m2" });
    s = reducer(s, { type: "turn/rerun", variantId: "v2", requestId: "r2", promptTokensEstimate: 9, now: 99 });
    const t = s.chats[0].turns[0];
    expect(t.variants).toHaveLength(2);
    expect(t.activeIdx).toBe(1);
    expect(t.variants[1]).toMatchObject({ id: "v2", model: "m2", status: "streaming" });
    expect(s.chats[0].updatedAt).toBe(99);
  });

  test("rerun replaces an empty errored last variant", () => {
    let s = send(base());
    s = reducer(s, { type: "variant/finish", variantId: "v1", status: "error" });
    s = reducer(s, { type: "turn/rerun", variantId: "v2", requestId: "r2", promptTokensEstimate: 1, now: 20 });
    const t = s.chats[0].turns[0];
    expect(t.variants).toHaveLength(1);
    expect(t.variants[0].id).toBe("v2");
    expect(t.activeIdx).toBe(0);
  });

  test("setActive clamps index", () => {
    let s = send(base());
    s = reducer(s, { type: "variant/delta", variantId: "v1", text: "a" });
    s = reducer(s, { type: "turn/rerun", variantId: "v2", requestId: "r2", promptTokensEstimate: 1, now: 20 });
    expect(reducer(s, { type: "turn/setActive", turnId: "t1", idx: 99 }).chats[0].turns[0].activeIdx).toBe(1);
    expect(reducer(s, { type: "turn/setActive", turnId: "t1", idx: -3 }).chats[0].turns[0].activeIdx).toBe(0);
  });

  test("delete active chat selects most recently updated remaining, or null", () => {
    let s = base();
    s = reducer(s, { type: "chat/new", id: "b", now: 5 });
    s = reducer(s, { type: "chat/new", id: "c", now: 3 });
    s = reducer(s, { type: "chat/select", id: "c" });
    s = reducer(s, { type: "chat/delete", id: "c" });
    expect(s.activeChatId).toBe("b");
    s = reducer(s, { type: "chat/delete", id: "a" });
    s = reducer(s, { type: "chat/delete", id: "b" });
    expect(s).toEqual({ chats: [], activeChatId: null });
  });

  test("deleting a non-active chat keeps selection", () => {
    let s = reducer(base(), { type: "chat/new", id: "b", now: 5 });
    s = reducer(s, { type: "chat/delete", id: "a" });
    expect(s.activeChatId).toBe("b");
  });

  test("setParams merges partial", () => {
    const s = reducer(base(), { type: "chat/setParams", params: { max_tokens: 9 } });
    expect(s.chats[0].params).toEqual({ temperature: 0.7, top_p: 1, max_tokens: 9, stop: [], seed: null });
  });
});

describe("chat/importShared", () => {
  const payload: SharePayload = {
    v: 1,
    model: "org/m",
    params: { temperature: 0.1, top_p: 0.5, max_tokens: 64, stop: ["x"], seed: 3 },
    system: "sys",
    messages: [
      { role: "user", content: "q1" },
      { role: "assistant", content: "a1" },
      { role: "user", content: "q2" },
      { role: "assistant", content: "a2" },
      { role: "user", content: "pending" },
    ],
  };
  const imp = (s: PlaygroundState, p: SharePayload = payload) =>
    reducer(s, { type: "chat/importShared", id: "new", payload: p, now: 99 });

  test("creates a new active chat without touching existing ones", () => {
    const before = base();
    const s = imp(before);
    expect(s.activeChatId).toBe("new");
    expect(s.chats).toHaveLength(2);
    expect(s.chats[1]).toBe(before.chats[0]);
    const c = s.chats[0];
    expect(c).toMatchObject({ id: "new", model: "org/m", systemPrompt: "sys", title: "q1", createdAt: 99, updatedAt: 99 });
    expect(c.params).toEqual(payload.params);
  });

  test("builds turns with done variants and a trailing user as draft", () => {
    const c = imp(base()).chats[0];
    expect(c.turns).toHaveLength(2);
    expect(c.draft).toBe("pending");
    const v = c.turns[1].variants[0];
    expect(c.turns[1]).toMatchObject({ user: "q2", activeIdx: 0 });
    expect(v).toMatchObject({ content: "a2", status: "done", error: null, model: "org/m", systemPrompt: "sys" });
    expect(v.meta).toEqual({ requestId: "", promptTokensEstimate: 0, ttftMs: null, durationMs: null, promptTokens: null, completionTokens: null, costUsd: null });
  });

  test("explicit draft is used", () => {
    const c = imp(base(), { ...payload, messages: [], draft: "start here" }).chats[0];
    expect(c.turns).toHaveLength(0);
    expect(c.draft).toBe("start here");
    expect(c.title).toBe("New chat");
  });

  test("survives serialize and load unchanged in turn and variant count", () => {
    const s = imp(base());
    const loaded = loadState(serializeState(s), { newId: () => "x", now: 1 });
    const c = loaded.chats.find((k) => k.id === "new")!;
    expect(c).toBeDefined();
    expect(c.turns.length).toBe(2);
    expect(c.turns.map((t) => t.variants.length)).toEqual([1, 1]);
    expect(c.turns[0].variants[0].status).toBe("done");
  });
});

describe("state/merge", () => {
  test("merges another tab's chats and keeps the active chat", () => {
    const s = base();
    const other = { ...newChat("other", 50, "m2"), title: "From another tab" };
    const next = reducer(s, { type: "state/merge", incoming: { chats: [other], activeChatId: "other" } });
    expect(next.chats.map((c) => c.id).sort()).toEqual(["a", "other"]);
    expect(next.activeChatId).toBe("a");
  });

  test("no-op merge returns the same state", () => {
    const s = base();
    expect(reducer(s, { type: "state/merge", incoming: { chats: [s.chats[0]], activeChatId: "a" } })).toBe(s);
  });
});

describe("variant/finish timestamps", () => {
  test("finish with now bumps the chat's updatedAt so other tabs pick it up", () => {
    let s = send(base());
    s = reducer(s, { type: "variant/finish", variantId: "v1", status: "done", now: 99 });
    expect(s.chats[0].updatedAt).toBe(99);
  });
});
