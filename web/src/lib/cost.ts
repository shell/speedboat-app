import type { Pricing } from "./api";
import type { Variant } from "../state/types";

export function estimateTokens(text: string): number {
  return text.length === 0 ? 0 : Math.ceil(text.length / 4);
}

export function costUsd(pricing: Pricing | undefined, promptTokens: number, completionTokens: number): number | null {
  if (!pricing) return null;
  return (promptTokens * pricing.input_per_mtok_usd + completionTokens * pricing.output_per_mtok_usd) / 1_000_000;
}

export function formatUsd(n: number | null): string {
  if (n === null) return "—";
  if (n === 0) return "$0";
  if (n < 0.0001) return "<$0.0001";
  return n >= 0.01 ? `$${n.toFixed(2)}` : `$${n.toFixed(4)}`;
}

export function formatMeta(
  v: Variant,
  pricing: Pricing | undefined,
): { ttft: string | null; speed: string | null; tokens: string; cost: string } {
  const m = v.meta;
  const exact = m.promptTokens !== null && m.completionTokens !== null;
  const prompt = exact ? m.promptTokens! : m.promptTokensEstimate;
  const completion = exact ? m.completionTokens! : estimateTokens(v.content);

  const ttft = m.ttftMs === null ? null : `${Math.round(m.ttftMs)} ms`;

  let speed: string | null = null;
  if (m.durationMs !== null && m.ttftMs !== null) {
    const window = m.durationMs - m.ttftMs;
    if (window > 0) speed = `${Math.round((completion / window) * 1000)} tok/s`;
  }

  const tokens = exact ? `${prompt} → ${completion} tok` : `≈${prompt} → ≈${completion} tok`;

  let cost: string;
  if (exact && m.costUsd !== null) {
    cost = formatUsd(m.costUsd);
  } else {
    const est = costUsd(pricing, prompt, completion);
    cost = est === null ? "—" : `≈${formatUsd(est)}`;
  }
  return { ttft, speed, tokens, cost };
}
