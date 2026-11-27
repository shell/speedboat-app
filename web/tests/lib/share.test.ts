import { describe, expect, test } from "vitest";
import { DEFAULT_PARAMS, newChat, type Chat, type Variant } from "../../src/state/types";
import { MAX_DECODED_BYTES, MAX_SHARE_INPUT_LENGTH, decodeShare, encodeShare, payloadFromChat, startingStateOnly, type SharePayload } from "../../src/lib/share";

const P: SharePayload = {
  v: 1,
  model: "org/model",
  params: { temperature: 0.2, top_p: 0.9, max_tokens: 100, stop: ["END"], seed: 7 },
  system: "Be terse. ünïcode ✓",
  messages: [
    { role: "user", content: "hi" },
    { role: "assistant", content: "hello" },
    { role: "user", content: "again" },
  ],
  draft: "next",
};

const variant = (id: string, content: string): Variant => ({
  id,
  model: "m",
  params: { ...DEFAULT_PARAMS, stop: [] },
  systemPrompt: "",
  content,
  status: "done",
  error: null,
  meta: { requestId: "", promptTokensEstimate: 0, ttftMs: null, durationMs: null, promptTokens: null, completionTokens: null, costUsd: null },
  createdAt: 1,
});

describe("share encoding", () => {
  test("round trip", async () => expect(await decodeShare(await encodeShare(P))).toEqual(P));

  test("encoded form is url safe", async () => {
    expect(await encodeShare(P)).toMatch(/^[A-Za-z0-9_-]+$/);
  });

  test("garbage is null", async () => {
    for (const s of ["", "!!!", "abc", (await encodeShare(P)).slice(0, 10)]) expect(await decodeShare(s)).toBeNull();
  });

  test("truncated link is null", async () => {
    const e = await encodeShare(P);
    expect(await decodeShare(e.slice(0, e.length - 20))).toBeNull();
  });

  test("newer version is null", async () => {
    expect(await decodeShare(await encodeShare({ ...P, v: 2 } as never))).toBeNull();
  });

  test("missing or ill-typed fields are null", async () => {
    const bad: unknown[] = [
      { ...P, params: undefined },
      { ...P, params: { ...P.params, temperature: "hot" } },
      { ...P, params: { ...P.params, stop: [1] } },
      { ...P, params: { ...P.params, seed: "x" } },
      { ...P, model: 3 },
      { ...P, system: null },
      { ...P, messages: [{ role: "system", content: "x" }] },
      { ...P, messages: [{ role: "user", content: 1 }] },
      { ...P, messages: "no" },
      { ...P, draft: 4 },
      null,
      [],
    ];
    for (const b of bad) expect(await decodeShare(await encodeShare(b as never))).toBeNull();
  });

  test("draft is optional", async () => {
    const { draft: _d, ...rest } = P;
    expect(await decodeShare(await encodeShare(rest))).toEqual(rest);
  });
});

describe("share decode limits", () => {
  test("input over the length cap is null", async () => {
    expect(await decodeShare("A".repeat(MAX_SHARE_INPUT_LENGTH + 1))).toBeNull();
  });

  test("a small link that inflates past the output cap is null", async () => {
    const bomb = { ...P, system: "a".repeat(MAX_DECODED_BYTES * 2) };
    const e = await encodeShare(bomb);
    expect(e.length).toBeLessThan(MAX_SHARE_INPUT_LENGTH);
    expect(await decodeShare(e)).toBeNull();
  });

  test("a payload over 32 KB round-trips", async () => {
    const big = { ...P, system: "lorem ipsum ".repeat(4000) };
    expect(big.system.length).toBeGreaterThan(32768);
    expect(await decodeShare(await encodeShare(big))).toEqual(big);
  });

  test("encoding incompressible data over 32 KB yields valid base64url", async () => {
    const noise = Array.from({ length: 60000 }, (_, i) => String.fromCharCode(33 + ((i * 7919 + (i >> 3) * 104729) % 90))).join("");
    expect(await encodeShare({ ...P, system: noise })).toMatch(/^[A-Za-z0-9_-]+$/);
  });
});

describe("payloadFromChat", () => {
  test("uses active variants and skips empty assistants", () => {
    const chat: Chat = {
      ...newChat("c", 1, "m"),
      systemPrompt: "sys",
      draft: "d",
      turns: [
        { id: "t1", user: "q1", activeIdx: 1, variants: [variant("a", "first"), variant("b", "second")] },
        { id: "t2", user: "q2", activeIdx: 0, variants: [variant("c", "")] },
      ],
    };
    expect(payloadFromChat(chat)).toEqual({
      v: 1,
      model: "m",
      params: chat.params,
      system: "sys",
      messages: [
        { role: "user", content: "q1" },
        { role: "assistant", content: "second" },
        { role: "user", content: "q2" },
      ],
      draft: "d",
    });
  });
});

describe("startingStateOnly", () => {
  test("keeps first user message as draft", () => {
    expect(startingStateOnly(P)).toEqual({ ...P, messages: [], draft: "hi" });
  });
  test("keeps existing draft when there are no messages", () => {
    expect(startingStateOnly({ ...P, messages: [] }).draft).toBe("next");
  });
});
