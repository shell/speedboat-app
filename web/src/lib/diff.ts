import type { Params, Variant } from "../state/types";

const PARAM_KEYS: (keyof Params)[] = ["temperature", "top_p", "max_tokens", "stop", "seed"];

function show(key: keyof Params, p: Params): string {
  if (key === "stop") return p.stop.length ? p.stop.join(", ") : "none";
  const v = p[key];
  return v === null ? "none" : String(v);
}

/** Human-readable list of what differs between two variants' settings; [] when identical. */
export function diffSettings(a: Variant, b: Variant): string[] {
  const out: string[] = [];
  if (a.model !== b.model) out.push(`model: ${a.model} → ${b.model}`);
  for (const k of PARAM_KEYS) {
    const x = show(k, a.params);
    const y = show(k, b.params);
    if (x !== y) out.push(`${k}: ${x} → ${y}`);
  }
  if (a.systemPrompt !== b.systemPrompt) out.push("system prompt changed");
  return out;
}
