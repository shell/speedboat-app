import { expect, test } from "vitest";
import { ApiError, fetchConfig, fetchMe, getOrgKey, putOrgKey, revokeOrgKey, fetchModels, login, logout, newRequestId, setUnauthenticatedHandler, streamChat, toShape } from "../../src/lib/api";
import type { ChatRequestBody } from "../../src/lib/api";

const enc = new TextEncoder();
const body: ChatRequestBody = {
  model: "m",
  messages: [{ role: "user", content: "hi" }],
  temperature: 1,
  top_p: 1,
  max_tokens: 10,
};

function sseResponse(chunks: string[], init: ResponseInit = { status: 200 }): Response {
  const stream = new ReadableStream<Uint8Array>({
    start(c) {
      for (const ch of chunks) c.enqueue(enc.encode(ch));
      c.close();
    },
  });
  return new Response(stream, init);
}

const delta = (t: string) => `data: ${JSON.stringify({ choices: [{ delta: { content: t } }] })}\n\n`;

async function run(fetchImpl: typeof fetch, extra: Partial<Parameters<typeof streamChat>[1]> = {}) {
  const deltas: string[] = [];
  let first = 0;
  const p = streamChat(body, {
    requestId: "rid-1",
    signal: new AbortController().signal,
    onDelta: (t) => deltas.push(t),
    onFirstToken: () => first++,
    fetchImpl,
    ...extra,
  });
  return { p, deltas, first: () => first };
}

test("streams deltas across chunk boundaries", async () => {
  const f = (async () =>
    sseResponse([
      'data: {"choices":[{"delta":{"content":"Hel',
      'lo"}}]}\n\ndata: {"choices":[{"delta":{"content":" world"}}]}\n\n',
      'data: {"choices":[{"delta":{},"finish_reason":"stop"}],"usage":{"prompt_tokens":5,"completion_tokens":2}}\n\ndata: [DONE]\n\n',
    ])) as typeof fetch;
  const { p, deltas, first } = await run(f);
  expect(await p).toEqual({ outcome: "done", usage: { prompt_tokens: 5, completion_tokens: 2 } });
  expect(deltas).toEqual(["Hello", " world"]);
  expect(first()).toBe(1);
});

test("sends request id and fault headers", async () => {
  let init: RequestInit | undefined;
  let url = "";
  const f = (async (u: string, i: RequestInit) => {
    url = u;
    init = i;
    return sseResponse(["data: [DONE]\n\n"]);
  }) as unknown as typeof fetch;
  const { p } = await run(f, { faults: { simulate: 429, dropAfter: 3 } });
  await p;
  const h = new Headers(init!.headers);
  expect(url).toBe("/api/chat/completions");
  expect(init!.method).toBe("POST");
  expect(h.get("X-Request-ID")).toBe("rid-1");
  expect(h.get("X-Debug-Simulate")).toBe("429");
  expect(h.get("X-Debug-Drop-After")).toBe("3");
  expect(h.get("Content-Type")).toBe("application/json");
  expect(JSON.parse(init!.body as string)).toEqual(body);
});

test("omits fault headers when unset", async () => {
  let init: RequestInit | undefined;
  const f = (async (_u: string, i: RequestInit) => {
    init = i;
    return sseResponse(["data: [DONE]\n\n"]);
  }) as unknown as typeof fetch;
  const { p } = await run(f, { faults: { simulate: null, dropAfter: null } });
  await p;
  const h = new Headers(init!.headers);
  expect(h.has("X-Debug-Simulate")).toBe(false);
  expect(h.has("X-Debug-Drop-After")).toBe(false);
});

test("json error envelope becomes ApiError", async () => {
  const env = { error: { type: "rate_limited", code: 429, message: "slow down", request_id: "srv-9", retryable: true } };
  const f = (async () =>
    new Response(JSON.stringify(env), { status: 429, headers: { "X-Request-ID": "hdr" } })) as unknown as typeof fetch;
  const { p } = await run(f);
  const err = await p.catch((e) => e);
  expect(err).toBeInstanceOf(ApiError);
  expect(toShape(err)).toEqual({ type: "rate_limited", code: 429, message: "slow down", requestId: "srv-9", retryable: true });
});

test("non-json 502 is app_unreachable", async () => {
  const f = (async () => new Response("<html>bad gateway</html>", { status: 502 })) as unknown as typeof fetch;
  const { p } = await run(f);
  const err = (await p.catch((e) => e)) as ApiError;
  expect(err.type).toBe("app_unreachable");
  expect(err.code).toBe(502);
  expect(err.retryable).toBe(true);
  expect(err.requestId).toBe("rid-1");
});

test("request id falls back to response header", async () => {
  const f = (async () =>
    new Response("nope", { status: 502, headers: { "X-Request-ID": "hdr" } })) as unknown as typeof fetch;
  const { p } = await run(f);
  expect(((await p.catch((e) => e)) as ApiError).requestId).toBe("hdr");
});

test("error event mid-stream keeps partial", async () => {
  const err = { error: { type: "upstream_dropped", code: 502, message: "dropped", request_id: "r", retryable: true } };
  const f = (async () => sseResponse([delta("Hi"), `data: ${JSON.stringify(err)}\n\n`])) as unknown as typeof fetch;
  const { p, deltas } = await run(f);
  const e = (await p.catch((x) => x)) as ApiError;
  expect(deltas).toEqual(["Hi"]);
  expect(e.type).toBe("upstream_dropped");
});

test("eof without DONE is stream_interrupted", async () => {
  const f = (async () => sseResponse([delta("Hi")])) as unknown as typeof fetch;
  const { p } = await run(f);
  const e = (await p.catch((x) => x)) as ApiError;
  expect(e.type).toBe("stream_interrupted");
  expect(e.code).toBe(0);
  expect(e.retryable).toBe(true);
});

test("abort resolves stopped", async () => {
  const controller = new AbortController();
  const f = (async (_u: string, i: RequestInit) => {
    const stream = new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(enc.encode(delta("Hi")));
        i.signal!.addEventListener("abort", () => c.error(new DOMException("aborted", "AbortError")));
      },
    });
    return new Response(stream, { status: 200 });
  }) as unknown as typeof fetch;
  const deltas: string[] = [];
  const p = streamChat(body, {
    requestId: "r",
    signal: controller.signal,
    onDelta: (t) => {
      deltas.push(t);
      controller.abort();
    },
    fetchImpl: f,
  });
  expect(await p).toEqual({ outcome: "stopped", usage: null });
  expect(deltas).toEqual(["Hi"]);
});

test("network failure is app_unreachable", async () => {
  const f = (async () => {
    throw new TypeError("Failed to fetch");
  }) as unknown as typeof fetch;
  const { p } = await run(f);
  const e = (await p.catch((x) => x)) as ApiError;
  expect(e.type).toBe("app_unreachable");
  expect(e.code).toBe(0);
  expect(e.retryable).toBe(true);
});

test("fetchModels returns data and throws ApiError on failure", async () => {
  const ok = (async () =>
    new Response(JSON.stringify({ object: "list", data: [{ id: "a" }] }))) as unknown as typeof fetch;
  expect(await fetchModels({ fetchImpl: ok })).toEqual([{ id: "a" }]);
  const bad = (async () => new Response("<html/>", { status: 502 })) as unknown as typeof fetch;
  await expect(fetchModels({ fetchImpl: bad })).rejects.toBeInstanceOf(ApiError);
});

test("fetchConfig maps snake_case", async () => {
  const f = (async () =>
    new Response(JSON.stringify({ faults_enabled: true, dashboard_url: "http://d", parasail_dashboard_url: "http://p" }))) as unknown as typeof fetch;
  expect(await fetchConfig({ fetchImpl: f })).toEqual({ faultsEnabled: true, dashboardUrl: "http://d", parasailDashboardUrl: "http://p" });
});

test("fetchConfig falls back on failure", async () => {
  const f = (async () => {
    throw new TypeError("x");
  }) as unknown as typeof fetch;
  expect(await fetchConfig({ fetchImpl: f })).toEqual({ faultsEnabled: false, dashboardUrl: null, parasailDashboardUrl: null });
});

test("newRequestId is a uuid", () => {
  expect(newRequestId()).toMatch(/^[0-9a-f-]{36}$/);
});

test("read failure mid-stream is stream_interrupted", async () => {
  const f = (async () => {
    const stream = new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(enc.encode(delta("Hi")));
      },
      pull(c) {
        c.error(new TypeError("network"));
      },
    });
    return new Response(stream, { status: 200, headers: { "X-Request-ID": "hdr" } });
  }) as unknown as typeof fetch;
  const { p, deltas } = await run(f);
  const e = (await p.catch((x) => x)) as ApiError;
  expect(e).toBeInstanceOf(ApiError);
  expect(e.type).toBe("stream_interrupted");
  expect(e.retryable).toBe(true);
  expect(e.requestId).toBe("hdr");
  expect(deltas).toEqual(["Hi"]);
});

test("fetchModels sends X-Request-ID", async () => {
  let init: RequestInit | undefined;
  const f = (async (_u: string, i: RequestInit) => {
    init = i;
    return new Response(JSON.stringify({ data: [] }));
  }) as unknown as typeof fetch;
  await fetchModels({ fetchImpl: f });
  const rid = (init?.headers as Record<string, string>)["X-Request-ID"];
  expect(rid).toMatch(/^[0-9a-f-]{36}$/);
});

test("fetchModels rejects a 200 body without a data list", async () => {
  let sent = "";
  const f = (async (_u: string, i: RequestInit) => {
    sent = (i.headers as Record<string, string>)["X-Request-ID"];
    return new Response(JSON.stringify({ object: "list" }));
  }) as unknown as typeof fetch;
  const e = (await fetchModels({ fetchImpl: f }).catch((x) => x)) as ApiError;
  expect(e).toBeInstanceOf(ApiError);
  expect(e.type).toBe("app_unreachable");
  expect(e.requestId).toBe(sent);
});

test("non-json 413 is request_too_large and not retryable", async () => {
  const f = (async () =>
    new Response("<html>413 Request Entity Too Large</html>", { status: 413 })) as unknown as typeof fetch;
  const { p } = await run(f);
  const e = (await p.catch((x) => x)) as ApiError;
  expect(e).toBeInstanceOf(ApiError);
  expect(e.type).toBe("request_too_large");
  expect(e.code).toBe(413);
  expect(e.retryable).toBe(false);
  expect(e.requestId).toBe("rid-1");
});

const ME = { user: { id: "u1", email: "a@x.io" }, org: { id: "o1", name: "Acme" }, role: "admin" };
const unauth = () =>
  new Response(JSON.stringify({ error: { type: "unauthenticated", code: 401, message: "Sign in", request_id: "r", retryable: false } }), {
    status: 401,
  });

test("fetchMe parses 200 and returns null on 401", async () => {
  const ok = (async () => new Response(JSON.stringify(ME))) as unknown as typeof fetch;
  expect(await fetchMe({ fetchImpl: ok })).toEqual(ME);
  const no = (async () => unauth()) as unknown as typeof fetch;
  expect(await fetchMe({ fetchImpl: no })).toBeNull();
  const bad = (async () => new Response("<html/>", { status: 502 })) as unknown as typeof fetch;
  await expect(fetchMe({ fetchImpl: bad })).rejects.toBeInstanceOf(ApiError);
});

test("unauthenticated handler fires on a 401 envelope from fetchModels", async () => {
  let n = 0;
  setUnauthenticatedHandler(() => n++);
  const no = (async () => unauth()) as unknown as typeof fetch;
  await expect(fetchModels({ fetchImpl: no })).rejects.toBeInstanceOf(ApiError);
  expect(n).toBe(1);
  const other = (async () => new Response("<html/>", { status: 502 })) as unknown as typeof fetch;
  await fetchModels({ fetchImpl: other }).catch(() => {});
  expect(n).toBe(1);
  setUnauthenticatedHandler(() => {});
});

test("login POSTs JSON same-origin and returns the identity", async () => {
  let init: RequestInit | undefined;
  let url = "";
  const f = (async (u: string, i: RequestInit) => {
    url = u;
    init = i;
    return new Response(JSON.stringify(ME));
  }) as unknown as typeof fetch;
  expect(await login("alice@acme.test", "pw", { fetchImpl: f })).toEqual(ME);
  expect(url).toBe("/api/auth/login");
  expect(init?.method).toBe("POST");
  expect(init?.credentials).toBe("same-origin");
  expect(JSON.parse(String(init?.body))).toEqual({ email: "alice@acme.test", password: "pw" });
});

test("login failure is the server's ApiError and does not fire the signed-out handler", async () => {
  let n = 0;
  setUnauthenticatedHandler(() => n++);
  const no = (async () => unauth()) as unknown as typeof fetch;
  await expect(login("a@b.c", "x", { fetchImpl: no })).rejects.toMatchObject({ type: "unauthenticated", code: 401 });
  expect(n).toBe(0);
  setUnauthenticatedHandler(() => {});
});

test("logout POSTs same-origin and resolves on 204", async () => {
  let init: RequestInit | undefined;
  let url = "";
  const f = (async (u: string, i: RequestInit) => {
    url = u;
    init = i;
    return new Response(null, { status: 204 });
  }) as unknown as typeof fetch;
  await logout({ fetchImpl: f });
  expect(url).toBe("/api/auth/logout");
  expect(init?.method).toBe("POST");
  expect(init?.credentials).toBe("same-origin");
});

test("streamChat sends credentials same-origin", async () => {
  let init: RequestInit | undefined;
  const f = (async (_u: string, i: RequestInit) => {
    init = i;
    return new Response("data: [DONE]\n\n");
  }) as unknown as typeof fetch;
  await streamChat({ model: "m", messages: [], temperature: 1, top_p: 1, max_tokens: 1 }, {
    requestId: "r", signal: new AbortController().signal, onDelta: () => {}, fetchImpl: f,
  });
  expect(init?.credentials).toBe("same-origin");
});

const META = { id: "k1", name: "prod", prefix: "psk-globex", last_four: "st1", created_by_email: "c@x.io", created_at: "2026-01-01T00:00:00Z" };

test("getOrgKey returns meta, or null for {key:null}", async () => {
  const f = (async () => new Response(JSON.stringify({ key: META }))) as unknown as typeof fetch;
  expect(await getOrgKey({ fetchImpl: f })).toEqual(META);
  const n = (async () => new Response(JSON.stringify({ key: null }))) as unknown as typeof fetch;
  expect(await getOrgKey({ fetchImpl: n })).toBeNull();
});

test("putOrgKey sends PUT JSON {name, secret} and returns the meta", async () => {
  let url = "";
  let init: RequestInit | undefined;
  const f = (async (u: string, i: RequestInit) => {
    url = u;
    init = i;
    return new Response(JSON.stringify({ key: META }));
  }) as unknown as typeof fetch;
  expect(await putOrgKey("prod", "psk-a-b", { fetchImpl: f })).toEqual(META);
  expect(url).toBe("/api/org/key");
  expect(init?.method).toBe("PUT");
  expect(init?.credentials).toBe("same-origin");
  const h = init?.headers as Record<string, string>;
  expect(h["Content-Type"]).toBe("application/json");
  expect(h["X-Request-ID"]).toBeTruthy();
  expect(JSON.parse(init?.body as string)).toEqual({ name: "prod", secret: "psk-a-b" });
});

test("putOrgKey surfaces the server message on 400 invalid_request", async () => {
  const f = (async () =>
    new Response(
      JSON.stringify({ error: { type: "invalid_request", code: 400, message: "Expected a key like psk-<access>-<secret>.", request_id: "r", retryable: false } }),
      { status: 400 },
    )) as unknown as typeof fetch;
  const e = await putOrgKey("n", "bad", { fetchImpl: f }).catch((x) => x);
  expect(e).toBeInstanceOf(ApiError);
  expect(e.type).toBe("invalid_request");
  expect(e.message).toBe("Expected a key like psk-<access>-<secret>.");
});

test("revokeOrgKey DELETEs and resolves on 204; a 401 fires the handler", async () => {
  let init: RequestInit | undefined;
  const f = (async (_u: string, i: RequestInit) => {
    init = i;
    return new Response(null, { status: 204 });
  }) as unknown as typeof fetch;
  await revokeOrgKey({ fetchImpl: f });
  expect(init?.method).toBe("DELETE");
  let n = 0;
  setUnauthenticatedHandler(() => n++);
  const no = (async () => unauth()) as unknown as typeof fetch;
  await expect(revokeOrgKey({ fetchImpl: no })).rejects.toBeInstanceOf(ApiError);
  expect(n).toBe(1);
  setUnauthenticatedHandler(() => {});
});
