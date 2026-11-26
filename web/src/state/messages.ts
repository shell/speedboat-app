import type { ChatMessage } from "../lib/api";
import type { Turn } from "./types";

export function buildMessages(priorTurns: Turn[], systemPrompt: string, userText: string): ChatMessage[] {
  const out: ChatMessage[] = [];
  if (systemPrompt.trim()) out.push({ role: "system", content: systemPrompt });
  for (const t of priorTurns) {
    out.push({ role: "user", content: t.user });
    const content = t.variants[t.activeIdx]?.content ?? "";
    if (content) out.push({ role: "assistant", content });
  }
  out.push({ role: "user", content: userText });
  return out;
}
