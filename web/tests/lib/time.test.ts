import { expect, test } from "vitest";
import { relativeTime } from "../../src/lib/time";

test("relativeTime buckets", () => {
  const now = 10 * 24 * 3_600_000;
  expect(relativeTime(now - 5_000, now)).toBe("just now");
  expect(relativeTime(now + 5_000, now)).toBe("just now");
  expect(relativeTime(now - 5 * 60_000, now)).toBe("5m ago");
  expect(relativeTime(now - 3 * 3_600_000, now)).toBe("3h ago");
  expect(relativeTime(now - 2 * 24 * 3_600_000, now)).toBe("2d ago");
  expect(relativeTime(now - 9 * 24 * 3_600_000, now)).not.toMatch(/ago/);
});
