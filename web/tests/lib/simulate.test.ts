import { describe, expect, test } from "vitest";
import { pickFollowUp, plainText, randomPauseMs, sentences, sleep, STARTER_PROMPTS } from "../../src/lib/simulate";

const seq = (...values: number[]) => {
  let i = 0;
  return () => values[i++ % values.length];
};

describe("plainText", () => {
  test("drops code blocks and markdown markers, keeps the words", () => {
    const md = "# Title\n\n- **Caching** saves `tokens` on [repeat](http://x) prompts.\n\n```py\nprint(1)\n```\n> Quoted line here.";
    expect(plainText(md)).toBe("Title Caching saves tokens on repeat prompts. Quoted line here.");
  });

  test("an unclosed fence at the end is dropped too", () => {
    expect(plainText("Some words here. ```js\nconst x = 1;")).toBe("Some words here.");
  });
});

describe("sentences", () => {
  test("splits after . ! ? and drops fragments under three words", () => {
    expect(sentences("One two three. Ok. Is this a question? Yes it is!")).toEqual([
      "One two three.",
      "Is this a question?",
      "Yes it is!",
    ]);
  });
});

describe("pickFollowUp", () => {
  const reply = "First sentence is here. Second one follows now. Third comes after. Fourth ends it all.";

  test("takes 1 to 3 consecutive sentences from a random start", () => {
    // start = floor(0.25 * 4) = 1; count = 1 + floor(0.5 * 3) = 2
    expect(pickFollowUp(reply, seq(0.25, 0.5))).toBe("Second one follows now. Third comes after.");
    // start = 0; count = 1
    expect(pickFollowUp(reply, seq(0, 0))).toBe("First sentence is here.");
  });

  test("near the end it takes what is left", () => {
    // start = 3; count = 3, but only one sentence remains
    expect(pickFollowUp(reply, seq(0.99, 0.99))).toBe("Fourth ends it all.");
  });

  test("an empty or code-only reply falls back to a starter prompt", () => {
    expect(STARTER_PROMPTS).toContain(pickFollowUp("", seq(0.5)));
    expect(STARTER_PROMPTS).toContain(pickFollowUp("```\nonly code\n```", seq(0)));
  });

  test("long picks are cut at a word boundary under 280 characters", () => {
    const long = `${"word ".repeat(100).trim()}.`;
    const out = pickFollowUp(long, seq(0, 0));
    expect(out.length).toBeLessThanOrEqual(281);
    expect(out.endsWith("…")).toBe(true);
    expect(out).not.toMatch(/\s…$/);
  });
});

describe("sleep", () => {
  test("resolves after the delay", async () => {
    await expect(sleep(1, new AbortController().signal)).resolves.toBeUndefined();
  });

  test("rejects with AbortError when aborted, before or during the wait", async () => {
    const before = new AbortController();
    before.abort();
    await expect(sleep(10_000, before.signal)).rejects.toMatchObject({ name: "AbortError" });

    const during = new AbortController();
    const p = sleep(10_000, during.signal);
    during.abort();
    await expect(p).rejects.toMatchObject({ name: "AbortError" });
  });
});

describe("randomPauseMs", () => {
  test("spans 1 to 7 seconds inclusive", () => {
    expect(randomPauseMs(() => 0)).toBe(1000);
    expect(randomPauseMs(() => 0.5)).toBe(4000);
    expect(randomPauseMs(() => 0.9999999)).toBe(7000);
  });
});
