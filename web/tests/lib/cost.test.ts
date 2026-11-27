import { describe, expect, test } from "vitest";
import { costUsd, estimateTokens, formatMeta, formatUsd } from "../../src/lib/cost";
import type { Variant } from "../../src/state/types";
import { DEFAULT_PARAMS } from "../../src/state/types";

const pricing = { input_per_mtok_usd: 0.4, output_per_mtok_usd: 0.8 };

function variant(over: Partial<Variant["meta"]> = {}, content = "", status: Variant["status"] = "done"): Variant {
  return {
    id: "v", model: "m", params: DEFAULT_PARAMS, systemPrompt: "", content, status, error: null, createdAt: 0,
    meta: {
      requestId: "r", promptTokensEstimate: 100, ttftMs: null, durationMs: null,
      promptTokens: null, completionTokens: null, costUsd: null, ...over,
    },
  };
}

test("estimateTokens", () => {
  expect(estimateTokens("")).toBe(0);
  expect(estimateTokens("abcd")).toBe(1);
  expect(estimateTokens("abcde")).toBe(2);
});

test("costUsd", () => {
  expect(costUsd(pricing, 1000, 500)).toBeCloseTo(0.0008);
  expect(costUsd(undefined, 1, 1)).toBeNull();
});

test("formatUsd", () => {
  expect(formatUsd(null)).toBe("—");
  expect(formatUsd(0)).toBe("$0");
  expect(formatUsd(0.00004)).toBe("<$0.0001");
  expect(formatUsd(0.00031)).toBe("$0.0003");
  expect(formatUsd(1.234)).toBe("$1.23");
});

describe("formatMeta", () => {
  test("exact", () => {
    const m = formatMeta(
      variant({ ttftMs: 182, durationMs: 2182, promptTokens: 12, completionTokens: 80, costUsd: 0.00031 }),
      pricing,
    );
    expect(m).toEqual({ ttft: "182 ms", speed: "40 tok/s", tokens: "12 → 80 tok", cost: "$0.0003" });
  });

  test("estimating", () => {
    const m = formatMeta(variant({ ttftMs: 100 }, "a".repeat(40), "streaming"), pricing);
    expect(m.tokens).toBe("≈100 → ≈10 tok");
    expect(m.cost.startsWith("≈")).toBe(true);
    expect(m.speed).toBeNull();
  });

  test("estimated speed when duration known but usage missing", () => {
    const m = formatMeta(variant({ ttftMs: 1000, durationMs: 2000 }, "a".repeat(40), "stopped"), pricing);
    expect(m.speed).toBe("10 tok/s");
  });

  test("no ttft, no speed on zero generation window", () => {
    expect(formatMeta(variant(), pricing).ttft).toBeNull();
    expect(formatMeta(variant({ ttftMs: 500, durationMs: 500, completionTokens: 5, promptTokens: 1 }), pricing).speed).toBeNull();
  });

  test("missing pricing gives bare dash", () => {
    expect(formatMeta(variant({ promptTokens: 1, completionTokens: 1 }), undefined).cost).toBe("—");
    expect(formatMeta(variant({}, "abcd"), undefined).cost).toBe("—");
  });

  test("exact tokens with null costUsd falls back to estimate", () => {
    const m = formatMeta(variant({ promptTokens: 1000, completionTokens: 500 }), pricing);
    expect(m.cost).toBe("≈$0.0008");
  });
});
