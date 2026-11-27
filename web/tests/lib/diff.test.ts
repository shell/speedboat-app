import { expect, test } from "vitest";
import { diffSettings } from "../../src/lib/diff";
import { DEFAULT_PARAMS, type Variant } from "../../src/state/types";

const v: Variant = {
  id: "v", model: "a", params: { ...DEFAULT_PARAMS }, systemPrompt: "", content: "", status: "done", error: null, createdAt: 0,
  meta: { requestId: "r", promptTokensEstimate: 0, ttftMs: null, durationMs: null, promptTokens: null, completionTokens: null, costUsd: null },
};

test("identical → []", () => expect(diffSettings(v, v)).toEqual([]));
test("model and temperature", () =>
  expect(diffSettings(v, { ...v, model: "b", params: { ...v.params, temperature: 0.2 } })).toEqual(["model: a → b", "temperature: 0.7 → 0.2"]));
test("system prompt", () => expect(diffSettings(v, { ...v, systemPrompt: "x" })).toEqual(["system prompt changed"]));
test("seed null shown as none", () => expect(diffSettings(v, { ...v, params: { ...v.params, seed: 7 } })).toEqual(["seed: none → 7"]));
test("stop joined, param order follows Params", () =>
  expect(diffSettings(v, { ...v, params: { ...v.params, stop: ["a", "b"], top_p: 0.5 } })).toEqual(["top_p: 1 → 0.5", "stop: none → a, b"]));
