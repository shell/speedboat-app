import { expect, test } from "vitest";
import { isUpwardScrollKey, nextStick } from "../../src/lib/scroll";

const sample = (prevTop: number, top: number) => ({ prevTop, top, scrollHeight: 2000, clientHeight: 500 });
// bottom = scrollTop 1500

test("any upward movement detaches, even inside the re-stick threshold", () => {
  expect(nextStick(true, sample(1500, 1496))).toBe(false);
  expect(nextStick(true, sample(1500, 1000))).toBe(false);
});

test("downward or programmatic moves near the bottom re-attach", () => {
  expect(nextStick(false, sample(1400, 1470))).toBe(true);
  expect(nextStick(true, sample(1000, 1500))).toBe(true);
});

test("downward moves far from the bottom don't re-attach", () => {
  expect(nextStick(false, sample(800, 900))).toBe(false);
});

test("clamped scrollTop after content shrank stays attached", () => {
  expect(nextStick(true, { prevTop: 1500, top: 1200, scrollHeight: 1700, clientHeight: 500 })).toBe(true);
});

test("upward scroll keys", () => {
  for (const key of ["ArrowUp", "PageUp", "Home"]) expect(isUpwardScrollKey({ key, shiftKey: false })).toBe(true);
  expect(isUpwardScrollKey({ key: " ", shiftKey: true })).toBe(true);
  expect(isUpwardScrollKey({ key: " ", shiftKey: false })).toBe(false);
  expect(isUpwardScrollKey({ key: "ArrowDown", shiftKey: false })).toBe(false);
});
