import type { Model } from "./api";

export function chatModels(models: Model[]): Model[] {
  return models.filter((m) => !m.capabilities || m.capabilities.includes("chat"));
}

export function modelLabel(m: Model): string {
  const parts = [m.id];
  if (m.context_length) parts.push(`${Math.round(m.context_length / 1000)}k ctx`);
  if (m.pricing) {
    parts.push(`$${m.pricing.input_per_mtok_usd.toFixed(2)} / $${m.pricing.output_per_mtok_usd.toFixed(2)} per Mtok`);
  }
  return parts.join(" · ");
}
