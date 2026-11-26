import { describe, expect, test } from "vitest";
import { loadState, safeWrite, serializeState } from "./persist";
import { reducer } from "./reducer";
import { newChat, type PlaygroundState } from "./types";

const init = { newId: () => "fresh", now: 1000 };

describe("persist", () => {
  test("round trip", () => {
    let s: PlaygroundState = { chats: [newChat("a", 1)], activeChatId: "a" };
    s = reducer(s, { type: "turn/send", turnId: "t", variantId: "v", user: "hi", requestId: "r", promptTokensEstimate: 1, now: 2 });
    s = reducer(s, { type: "variant/delta", variantId: "v", text: "yo" });
    s = reducer(s, { type: "variant/finish", variantId: "v", status: "done" });
    expect(loadState(serializeState(s), init)).toEqual(s);
  });

  test("null, garbage, or unknown version → one fresh chat", () => {
    for (const raw of [null, "{bad", "null", JSON.stringify({ version: 99, state: {} })]) {
      const s = loadState(raw, init);
      expect(s.chats).toEqual([newChat("fresh", 1000)]);
      expect(s.activeChatId).toBe("fresh");
    }
  });

  test("valid data with zero chats creates one", () => {
    const raw = JSON.stringify({ version: 1, state: { chats: [], activeChatId: null } });
    const s = loadState(raw, init);
    expect(s.chats).toHaveLength(1);
    expect(s.activeChatId).toBe("fresh");
  });

  test("streaming variants load as stopped", () => {
    let s: PlaygroundState = { chats: [newChat("a", 1)], activeChatId: "a" };
    s = reducer(s, { type: "turn/send", turnId: "t", variantId: "v", user: "hi", requestId: "r", promptTokensEstimate: 1, now: 2 });
    const loaded = loadState(serializeState(s), init);
    expect(loaded.chats[0].turns[0].variants[0].status).toBe("stopped");
  });

  test("keeps only the 50 most recently updated chats", () => {
    const chats = Array.from({ length: 60 }, (_, i) => newChat(`c${i}`, i));
    const s = loadState(serializeState({ chats, activeChatId: "c0" }), init);
    expect(s.chats).toHaveLength(50);
    expect(s.chats.map((c) => c.id)).not.toContain("c9");
    expect(s.chats.map((c) => c.id)).toContain("c10");
    expect(s.activeChatId).toBe("c59");
  });

  test("dangling activeChatId falls back to an existing chat", () => {
    const raw = JSON.stringify({ version: 1, state: { chats: [newChat("a", 1)], activeChatId: "zzz" } });
    expect(loadState(raw, init).activeChatId).toBe("a");
  });

  test("safeWrite returns false when storage throws", () =>
    expect(safeWrite({ setItem: () => { throw new DOMException("full", "QuotaExceededError"); } }, "k", "v")).toBe(false));

  test("safeWrite returns true on success", () => {
    const m = new Map<string, string>();
    expect(safeWrite({ setItem: (k, v) => void m.set(k, v) }, "k", "v")).toBe(true);
    expect(m.get("k")).toBe("v");
  });
});
