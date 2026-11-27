import { describe, expect, test } from "vitest";
import { buildMessages } from "../../src/state/messages";
import { DEFAULT_PARAMS, type Turn, type Variant } from "../../src/state/types";

const variant = (id: string, content: string): Variant => ({
  id, model: "m", params: DEFAULT_PARAMS, systemPrompt: "", content, status: "done", error: null, createdAt: 0,
  meta: { requestId: id, promptTokensEstimate: 0, ttftMs: null, durationMs: null, promptTokens: null, completionTokens: null, costUsd: null },
});
const turn = (id: string, user: string, variants: Variant[], activeIdx = 0): Turn => ({ id, user, variants, activeIdx });

describe("buildMessages", () => {
  test("system only when non-blank; uses active variant content", () => {
    const turns = [turn("t1", "q1", [variant("a", "first"), variant("b", "second")], 1)];
    expect(buildMessages(turns, "  ", "q2")).toEqual([
      { role: "user", content: "q1" },
      { role: "assistant", content: "second" },
      { role: "user", content: "q2" },
    ]);
    expect(buildMessages([], "be nice", "hi")).toEqual([
      { role: "system", content: "be nice" },
      { role: "user", content: "hi" },
    ]);
  });

  test("skips assistant message with empty content", () => {
    const turns = [turn("t1", "q1", [variant("a", "")])];
    expect(buildMessages(turns, "", "q2")).toEqual([
      { role: "user", content: "q1" },
      { role: "user", content: "q2" },
    ]);
  });
});
