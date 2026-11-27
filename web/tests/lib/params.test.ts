import { expect, test } from "vitest";
import { countStop, PARAM_BOUNDS, parseMaxTokens, parseSeed, parseStop, promptEstimate, requestBody } from "../../src/lib/params";
import { DEFAULT_PARAMS } from "../../src/state/types";

test("parseStop trims, drops blanks, caps at 4", () => {
  expect(parseStop("")).toEqual([]);
  expect(parseStop(" ###, END ,, ")).toEqual(["###", "END"]);
  expect(parseStop("a,b,c,d,e")).toEqual(["a", "b", "c", "d"]);
  expect(countStop("a,b,c,d,e,")).toBe(5);
});

test("parseSeed: blank is null, integers pass, the rest is invalid", () => {
  expect(parseSeed("  ")).toBeNull();
  expect(parseSeed("42")).toBe(42);
  expect(parseSeed("-1")).toBe(-1);
  expect(parseSeed("1.5")).toBeUndefined();
  expect(parseSeed("abc")).toBeUndefined();
});

test("requestBody omits empty stop and null seed", () => {
  const messages = [{ role: "user" as const, content: "hi" }];
  expect(requestBody("m", DEFAULT_PARAMS, messages)).toEqual({
    model: "m", messages, temperature: 0.7, top_p: 1, max_tokens: 512,
  });
  const body = requestBody("m", { ...DEFAULT_PARAMS, stop: ["END"], seed: 7 }, messages);
  expect(body.stop).toEqual(["END"]);
  expect(body.seed).toBe(7);
});

test("promptEstimate sums estimateTokens over messages", () => {
  expect(promptEstimate([
    { role: "system", content: "abcd" },
    { role: "user", content: "abcde" },
  ])).toBe(3);
});

test("param bounds match BFF validation", () => {
  expect(PARAM_BOUNDS.top_p).toEqual({ min: 0.01, max: 1 });
  expect(PARAM_BOUNDS.max_tokens).toEqual({ min: 1, max: 32768 });
});

test("parseMaxTokens accepts whole numbers in 1..32768 only", () => {
  expect(parseMaxTokens("1")).toBe(1);
  expect(parseMaxTokens("32768")).toBe(32768);
  expect(parseMaxTokens("32769")).toBeUndefined();
  expect(parseMaxTokens("0")).toBeUndefined();
  expect(parseMaxTokens("1.5")).toBeUndefined();
  expect(parseMaxTokens("")).toBeUndefined();
  expect(parseMaxTokens("abc")).toBeUndefined();
});
