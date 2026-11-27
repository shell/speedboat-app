import { expect, test } from "vitest";
import { createSseParser } from "../../src/lib/sse";

test("parser joins split events", () => {
  const p = createSseParser();
  expect(p.feed('data: {"a"')).toEqual([]);
  expect(p.feed(":1}\n\n")).toEqual([{ event: null, data: '{"a":1}' }]);
});

test("parser handles CRLF", () => {
  expect(createSseParser().feed("data: x\r\n\r\n")).toEqual([{ event: null, data: "x" }]);
});

test("parser handles event names, multi-line data and comments", () => {
  const out = createSseParser().feed(": ping\n\nevent: foo\ndata: a\ndata: b\n\n");
  expect(out).toEqual([{ event: "foo", data: "a\nb" }]);
});

test("parser handles CRLF split between chunks", () => {
  const p = createSseParser();
  expect(p.feed("data: x\r")).toEqual([]);
  expect(p.feed("\n\r\ndata: y\n\n")).toEqual([
    { event: null, data: "x" },
    { event: null, data: "y" },
  ]);
});
