export type SseEvent = { event: string | null; data: string };

export function createSseParser(): { feed(text: string): SseEvent[] } {
  let buffer = "";
  return {
    feed(text: string): SseEvent[] {
      buffer += text;
      // Normalize line endings; keep a trailing lone \r (may be half of \r\n).
      const held = buffer.endsWith("\r") ? "\r" : "";
      const normalized = (held ? buffer.slice(0, -1) : buffer).replace(/\r\n?/g, "\n");
      const parts = normalized.split("\n\n");
      buffer = (parts.pop() ?? "") + held;
      const events: SseEvent[] = [];
      for (const block of parts) {
        let event: string | null = null;
        const data: string[] = [];
        for (const line of block.split("\n")) {
          if (line === "" || line.startsWith(":")) continue;
          const i = line.indexOf(":");
          const field = i === -1 ? line : line.slice(0, i);
          let value = i === -1 ? "" : line.slice(i + 1);
          if (value.startsWith(" ")) value = value.slice(1);
          if (field === "event") event = value;
          else if (field === "data") data.push(value);
        }
        if (data.length > 0 || event !== null) events.push({ event, data: data.join("\n") });
      }
      return events;
    },
  };
}
