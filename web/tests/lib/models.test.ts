import { expect, test } from "vitest";
import { chatModels, modelLabel } from "../../src/lib/models";

test("chatModels keeps models without capabilities, drops audio-only", () => {
  const out = chatModels([
    { id: "a" },
    { id: "b", capabilities: ["chat"] },
    { id: "c", capabilities: ["audio"] },
  ]);
  expect(out.map((m) => m.id)).toEqual(["a", "b"]);
});

test("modelLabel omits missing parts", () => {
  expect(modelLabel({ id: "m" })).toBe("m");
  expect(modelLabel({ id: "m", context_length: 0 })).toBe("m");
  expect(modelLabel({ id: "m", pricing: { input_per_mtok_usd: 1, output_per_mtok_usd: 2 } })).toBe("m · $1.00 / $2.00 per Mtok");
});

test("modelLabel full", () => {
  expect(
    modelLabel({
      id: "parasail-llama-3.1-70b-instruct",
      context_length: 131072,
      pricing: { input_per_mtok_usd: 0.4, output_per_mtok_usd: 0.8 },
    }),
  ).toBe("parasail-llama-3.1-70b-instruct · 131k ctx · $0.40 / $0.80 per Mtok");
});
