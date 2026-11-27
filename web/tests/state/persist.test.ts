import { describe, expect, test } from "vitest";
import { LEGACY_STORAGE_KEY, dropLegacy, storageKeyFor, loadState, parsePersisted, safeWrite, serializeState } from "../../src/state/persist";
import { reducer } from "../../src/state/reducer";
import { newChat, type Chat, type PlaygroundState } from "../../src/state/types";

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

  const wrap = (chats: unknown[]) => JSON.stringify({ version: 1, state: { chats, activeChatId: "good" } });
  const withTurn = (variants: number, activeIdx: number) => {
    let s: PlaygroundState = { chats: [newChat("c", 1)], activeChatId: "c" };
    s = reducer(s, { type: "turn/send", turnId: "t", variantId: "v0", user: "hi", requestId: "r", promptTokensEstimate: 1, now: 2 });
    for (let i = 1; i < variants; i++) {
      s = reducer(s, { type: "variant/delta", variantId: `v${i - 1}`, text: "x" });
      s = reducer(s, { type: "turn/rerun", variantId: `v${i}`, requestId: "r", promptTokensEstimate: 1, now: 3 });
    }
    const chat = s.chats[0];
    return { ...chat, turns: [{ ...chat.turns[0], activeIdx }] };
  };

  test("drops chats with malformed nested data, keeps valid ones", () => {
    const good = newChat("good", 1);
    for (const bad of [
      { ...newChat("b", 2), turns: [null] },
      { ...newChat("b", 2), turns: [{ id: "t", user: "u" }] },
      { ...newChat("b", 2), title: 5 },
      { ...withTurn(1, 0), turns: [{ ...withTurn(1, 0).turns[0], variants: [{ id: "v" }] }] },
    ]) {
      const s = loadState(wrap([good, bad]), init);
      expect(s.chats.map((c) => c.id)).toEqual(["good"]);
    }
  });

  test("normalises params missing stop", () => {
    const c = { ...newChat("good", 1), params: { temperature: 0.1, top_p: 1, max_tokens: 5, seed: null } };
    expect(loadState(wrap([c]), init).chats[0].params.stop).toEqual([]);
  });

  test("clamps activeIdx into range", () => {
    expect(loadState(wrap([{ ...withTurn(2, 7), id: "good" }]), init).chats[0].turns[0].activeIdx).toBe(1);
    expect(loadState(wrap([{ ...withTurn(2, -4), id: "good" }]), init).chats[0].turns[0].activeIdx).toBe(0);
  });
});

describe("parsePersisted", () => {
  const chat = (id: string, updatedAt: number, title = id): Chat => ({ ...newChat(id, 1), title, updatedAt });
  const st = (chats: Chat[], activeChatId: string | null): PlaygroundState => ({ chats, activeChatId });

  test("parsePersisted returns null for garbage and empty state", () => {
    expect(parsePersisted("{bad")).toBeNull();
    expect(parsePersisted(JSON.stringify({ version: 1, state: { chats: [], activeChatId: null } }))).toBeNull();
    const s = st([chat("a", 5)], "a");
    expect(parsePersisted(serializeState(s))).toEqual(s);
  });
});

describe("per-user keys", () => {
  test("storageKeyFor is per user", () => {
    expect(storageKeyFor("u1")).toBe("speedboat.playground.u1");
    expect(storageKeyFor("u1")).not.toBe(storageKeyFor("u2"));
  });

  test("dropLegacy removes only the legacy key", () => {
    const removed: string[] = [];
    dropLegacy({ removeItem: (k) => void removed.push(k) });
    expect(LEGACY_STORAGE_KEY).toBe("speedboat.playground");
    expect(removed).toEqual(["speedboat.playground"]);
  });

  test("dropLegacy swallows storage errors", () => {
    expect(() => dropLegacy({ removeItem: () => { throw new Error("blocked"); } })).not.toThrow();
  });
});
