import { expect, test } from "vitest";
import { countStop, parseSeed, parseStop, promptEstimate, requestBody } from "./params";
import { DEFAULT_PARAMS } from "../state/types";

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
