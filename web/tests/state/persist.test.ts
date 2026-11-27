import { describe, expect, test } from "vitest";
import { loadState, mergeStates, parsePersisted, safeWrite, serializeState } from "../../src/state/persist";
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

describe("mergeStates", () => {
  const chat = (id: string, updatedAt: number, title = id): Chat => ({ ...newChat(id, 1), title, updatedAt });
  const st = (chats: Chat[], activeChatId: string | null): PlaygroundState => ({ chats, activeChatId });
  const streaming = (id: string, updatedAt: number): Chat => {
    const s = reducer(st([chat(id, 1)], id), {
      type: "turn/send", turnId: "t", variantId: "v", user: "hi", requestId: "r", promptTokensEstimate: 1, now: updatedAt,
    });
    return s.chats[0];
  };

  test("newer updatedAt wins; ties keep the local copy", () => {
    const local = st([chat("a", 5, "local-a"), chat("b", 5, "local-b")], "a");
    const incoming = st([chat("a", 9, "remote-a"), chat("b", 5, "remote-b")], "b");
    const m = mergeStates(local, incoming);
    expect(m.chats.find((c) => c.id === "a")!.title).toBe("remote-a");
    expect(m.chats.find((c) => c.id === "b")!.title).toBe("local-b");
  });

  test("older incoming copy does not replace local", () => {
    const local = st([chat("a", 9, "local-a")], "a");
    expect(mergeStates(local, st([chat("a", 2, "remote-a")], "a"))).toBe(local);
  });

  test("a chat streaming in this tab is never replaced", () => {
    const s = streaming("a", 5);
    const local = st([s], "a");
    const m = mergeStates(local, st([chat("a", 99, "remote-a")], "a"));
    expect(m).toBe(local);
    expect(m.chats[0].turns[0].variants[0].status).toBe("streaming");
  });

  test("union of chats keeps this tab's activeChatId", () => {
    const local = st([chat("a", 5)], "a");
    const m = mergeStates(local, st([chat("shared", 7), chat("b", 6)], "shared"));
    expect(m.chats.map((c) => c.id).sort()).toEqual(["a", "b", "shared"]);
    expect(m.activeChatId).toBe("a");
  });

  test("unchanged merge returns the same state object (no re-write)", () => {
    const local = st([chat("a", 5), chat("b", 6)], "a");
    expect(mergeStates(local, st([chat("a", 5), chat("b", 6)], "b"))).toBe(local);
  });

  test("cap is still applied after the merge", () => {
    const local = st(Array.from({ length: 30 }, (_, i) => chat(`l${i}`, 100 + i)), "l29");
    const incoming = st(Array.from({ length: 30 }, (_, i) => chat(`r${i}`, i)), "r0");
    const m = mergeStates(local, incoming);
    expect(m.chats).toHaveLength(50);
    expect(m.chats.map((c) => c.id)).not.toContain("r9");
    expect(m.chats.map((c) => c.id)).toContain("r10");
    expect(m.activeChatId).toBe("l29");
  });

  test("parsePersisted returns null for garbage and empty state", () => {
    expect(parsePersisted("{bad")).toBeNull();
    expect(parsePersisted(JSON.stringify({ version: 1, state: { chats: [], activeChatId: null } }))).toBeNull();
    const s = st([chat("a", 5)], "a");
    expect(parsePersisted(serializeState(s))).toEqual(s);
  });
});
