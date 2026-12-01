// Pure helpers for "Simulate user activity": pick the next prompt from the previous reply.

/** Openers for an empty chat, and the fallback when a reply has no usable sentence. */
export const STARTER_PROMPTS = [
  "Explain prompt caching in 3 bullets.",
  "Write a Python function that retries an HTTP call with exponential backoff.",
  "When should I fine-tune instead of writing a longer system prompt?",
];

const MAX_SENTENCES = 3;
const MAX_CHARS = 280;
const MIN_WORDS = 3;

/** Markdown reduced to prose: code blocks dropped, inline markup and list/heading markers removed. */
export function plainText(markdown: string): string {
  return markdown
    .replace(/```[\s\S]*?(```|$)/g, " ") // fenced code, including an unclosed fence at the end
    .replace(/`([^`]*)`/g, "$1")
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1") // links and images keep their text
    .replace(/^\s{0,3}(#{1,6}\s+|>\s?|[-*+]\s+|\d+[.)]\s+)/gm, "")
    .replace(/[*_~]{1,3}([^*_~]+)[*_~]{1,3}/g, "$1")
    .replace(/\s+/g, " ")
    .trim();
}

/** Sentences of at least MIN_WORDS words, split after . ! or ? */
export function sentences(text: string): string[] {
  return text
    .split(/(?<=[.!?])\s+/)
    .map((s) => s.trim())
    .filter((s) => s.split(/\s+/).length >= MIN_WORDS);
}

/**
 * The next simulated prompt: 1 to 3 consecutive sentences from a random place in the reply,
 * capped at MAX_CHARS. A random starter prompt when the reply has none. `rand` returns [0, 1).
 */
export function pickFollowUp(reply: string, rand: () => number = Math.random): string {
  const all = sentences(plainText(reply));
  if (all.length === 0) return STARTER_PROMPTS[Math.floor(rand() * STARTER_PROMPTS.length)];
  const start = Math.floor(rand() * all.length);
  const count = 1 + Math.floor(rand() * MAX_SENTENCES);
  const text = all.slice(start, start + count).join(" ");
  return text.length <= MAX_CHARS ? text : text.slice(0, MAX_CHARS).replace(/\s+\S*$/, "") + "…";
}

const MIN_PAUSE_MS = 1000;
const MAX_PAUSE_MS = 7000;

/** A random pause between responses, 1 to 7 seconds, so the traffic looks less like a metronome. */
export function randomPauseMs(rand: () => number = Math.random): number {
  return MIN_PAUSE_MS + Math.floor(rand() * (MAX_PAUSE_MS - MIN_PAUSE_MS + 1));
}

/** Resolves after `ms`, or rejects with an AbortError as soon as `signal` aborts. */
export function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const abort = () => {
      clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    if (signal.aborted) return abort();
    timer = setTimeout(() => {
      signal.removeEventListener("abort", abort);
      resolve();
    }, ms);
    signal.addEventListener("abort", abort, { once: true });
  });
}
