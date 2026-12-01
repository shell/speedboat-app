import { createSseParser } from "./sse";

export type ApiErrorShape = {
  type: string;
  code: number;
  message: string;
  requestId: string;
  retryable: boolean;
};

export class ApiError extends Error {
  type: string;
  code: number;
  requestId: string;
  retryable: boolean;

  constructor(type: string, code: number, message: string, requestId: string, retryable: boolean) {
    super(message);
    this.name = "ApiError";
    this.type = type;
    this.code = code;
    this.requestId = requestId;
    this.retryable = retryable;
  }
}

export function toShape(e: ApiError): ApiErrorShape {
  return { type: e.type, code: e.code, message: e.message, requestId: e.requestId, retryable: e.retryable };
}

export type Pricing = { input_per_mtok_usd: number; output_per_mtok_usd: number };
export type Model = { id: string; context_length?: number; capabilities?: string[]; pricing?: Pricing };
export type AppConfig = { faultsEnabled: boolean; dashboardUrl: string | null; parasailDashboardUrl: string | null };
export type Faults = { simulate: number | null; dropAfter: number | null };
export type ChatMessage = { role: "system" | "user" | "assistant"; content: string };
export type ChatRequestBody = {
  model: string;
  messages: ChatMessage[];
  temperature: number;
  top_p: number;
  max_tokens: number;
  stop?: string[];
  seed?: number;
};
export type Me = {
  user: { id: string; email: string };
  org: { id: string; name: string };
  role: "admin" | "member";
};
export type Usage = { prompt_tokens: number; completion_tokens: number };

type FetchOpts = { signal?: AbortSignal; fetchImpl?: typeof fetch };

export function newRequestId(): string {
  return crypto.randomUUID();
}

function isAbort(e: unknown): boolean {
  return e instanceof Error && e.name === "AbortError";
}

function errorFromEnvelope(payload: unknown, headerId: string | null, fallbackId: string): ApiError | null {
  const err = (payload as { error?: Record<string, unknown> } | null)?.error;
  if (!err || typeof err !== "object") return null;
  return new ApiError(
    String(err.type ?? "unknown_error"),
    typeof err.code === "number" ? err.code : 0,
    String(err.message ?? "Unknown error"),
    typeof err.request_id === "string" && err.request_id ? err.request_id : (headerId ?? fallbackId),
    err.retryable === true,
  );
}

let onUnauthenticated: () => void = () => {};

/** Called whenever an API response carries an `unauthenticated` error envelope. */
export function setUnauthenticatedHandler(fn: () => void): void {
  onUnauthenticated = fn;
}

async function errorFromResponse(res: Response, fallbackId: string): Promise<ApiError> {
  const err = await parseError(res, fallbackId);
  if (err.type === "unauthenticated") onUnauthenticated();
  return err;
}

async function parseError(res: Response, fallbackId: string): Promise<ApiError> {
  const headerId = res.headers.get("X-Request-ID");
  let payload: unknown = null;
  try {
    payload = JSON.parse(await res.text());
  } catch {
    // non-JSON body (e.g. nginx HTML 502)
  }
  const envelope = errorFromEnvelope(payload, headerId, fallbackId);
  if (envelope) return envelope;
  if (res.status === 413) {
    // nginx client_max_body_size rejects before the BFF sees the request.
    return new ApiError("request_too_large", 413, "Request too large (HTTP 413)", headerId ?? fallbackId, false);
  }
  return new ApiError("app_unreachable", res.status, `Service unavailable (HTTP ${res.status})`, headerId ?? fallbackId, true);
}

function unreachable(requestId: string): ApiError {
  return new ApiError("app_unreachable", 0, "Could not reach the server", requestId, true);
}

export async function fetchModels(opts: FetchOpts = {}): Promise<Model[]> {
  const f = opts.fetchImpl ?? fetch;
  const rid = newRequestId();
  let res: Response;
  try {
    res = await f("/api/models", { signal: opts.signal, headers: { "X-Request-ID": rid }, credentials: "same-origin" });
  } catch (e) {
    if (e instanceof TypeError) throw unreachable(rid);
    throw e;
  }
  if (!res.ok) throw await errorFromResponse(res, rid);
  let body: { data?: unknown } | null;
  try {
    body = (await res.json()) as { data?: unknown } | null;
  } catch {
    body = null;
  }
  if (!body || !Array.isArray(body.data)) throw unreachable(res.headers.get("X-Request-ID") ?? rid);
  return body.data as Model[];
}

export async function fetchMe(opts: FetchOpts = {}): Promise<Me | null> {
  const f = opts.fetchImpl ?? fetch;
  const rid = newRequestId();
  let res: Response;
  try {
    res = await f("/api/auth/me", { signal: opts.signal, headers: { "X-Request-ID": rid }, credentials: "same-origin" });
  } catch (e) {
    if (e instanceof TypeError) throw unreachable(rid);
    throw e;
  }
  if (res.status === 401) return null;
  if (!res.ok) throw await parseError(res, rid);
  try {
    const me = (await res.json()) as Me | null;
    if (me?.user?.id && me.org && (me.role === "admin" || me.role === "member")) return me;
  } catch {
    // fall through
  }
  throw unreachable(res.headers.get("X-Request-ID") ?? rid);
}

/** Sign in with email and password. Resolves to the identity; rejects with the server's ApiError
 * (401 bad credentials, 403 no organization) without firing the signed-out handler. */
export async function login(email: string, password: string, opts: Pick<FetchOpts, "fetchImpl"> = {}): Promise<Me> {
  const rid = newRequestId();
  let res: Response;
  try {
    res = await (opts.fetchImpl ?? fetch)("/api/auth/login", {
      method: "POST",
      headers: { "X-Request-ID": rid, "Content-Type": "application/json" },
      credentials: "same-origin",
      body: JSON.stringify({ email, password }),
    });
  } catch {
    throw unreachable(rid);
  }
  if (!res.ok) throw await parseError(res, rid);
  try {
    const me = (await res.json()) as Me | null;
    if (me?.user?.id && me.org && (me.role === "admin" || me.role === "member")) return me;
  } catch {
    // fall through
  }
  throw unreachable(res.headers.get("X-Request-ID") ?? rid);
}

export async function logout(opts: Pick<FetchOpts, "fetchImpl"> = {}): Promise<void> {
  const rid = newRequestId();
  let res: Response;
  try {
    res = await (opts.fetchImpl ?? fetch)("/api/auth/logout", {
      method: "POST",
      headers: { "X-Request-ID": rid },
      credentials: "same-origin",
    });
  } catch {
    throw unreachable(rid);
  }
  if (!res.ok) throw await parseError(res, rid);
}

export type KeyMeta = {
  id: string;
  name: string;
  prefix: string;
  last_four: string;
  created_by_email: string;
  created_at: string;
};

async function orgKeyRequest(method: string, body: unknown, fetchImpl?: typeof fetch): Promise<Response> {
  const rid = newRequestId();
  const headers: Record<string, string> = { "X-Request-ID": rid };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await (fetchImpl ?? fetch)("/api/org/key", {
      method,
      headers,
      credentials: "same-origin",
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw unreachable(rid);
  }
  if (!res.ok) throw await errorFromResponse(res, rid);
  return res;
}

async function keyFromResponse(res: Response): Promise<KeyMeta | null> {
  try {
    const j = (await res.json()) as { key?: KeyMeta | null } | null;
    if (j && j.key === null) return null;
    if (j?.key && typeof j.key.id === "string") return j.key;
  } catch {
    // fall through
  }
  throw unreachable(res.headers.get("X-Request-ID") ?? "");
}

export async function getOrgKey(opts: Pick<FetchOpts, "fetchImpl"> = {}): Promise<KeyMeta | null> {
  return keyFromResponse(await orgKeyRequest("GET", undefined, opts.fetchImpl));
}

export async function putOrgKey(name: string, secret: string, opts: Pick<FetchOpts, "fetchImpl"> = {}): Promise<KeyMeta> {
  const k = await keyFromResponse(await orgKeyRequest("PUT", { name, secret }, opts.fetchImpl));
  if (!k) throw unreachable("");
  return k;
}

export async function revokeOrgKey(opts: Pick<FetchOpts, "fetchImpl"> = {}): Promise<void> {
  await orgKeyRequest("DELETE", undefined, opts.fetchImpl);
}

export async function fetchConfig(opts: FetchOpts = {}): Promise<AppConfig> {
  const fallback: AppConfig = { faultsEnabled: false, dashboardUrl: null, parasailDashboardUrl: null };
  try {
    const res = await (opts.fetchImpl ?? fetch)("/api/config", { signal: opts.signal });
    if (!res.ok) return fallback;
    const j = (await res.json()) as { faults_enabled?: unknown; dashboard_url?: unknown; parasail_dashboard_url?: unknown };
    return {
      faultsEnabled: j.faults_enabled === true,
      dashboardUrl: typeof j.dashboard_url === "string" ? j.dashboard_url : null,
      parasailDashboardUrl: typeof j.parasail_dashboard_url === "string" ? j.parasail_dashboard_url : null,
    };
  } catch {
    return fallback;
  }
}

export async function streamChat(
  body: ChatRequestBody,
  opts: {
    requestId: string;
    signal: AbortSignal;
    faults?: Faults;
    onDelta: (text: string) => void;
    onFirstToken?: () => void;
    fetchImpl?: typeof fetch;
  },
): Promise<{ outcome: "done" | "stopped"; usage: Usage | null }> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    "X-Request-ID": opts.requestId,
  };
  if (opts.faults?.simulate != null) headers["X-Debug-Simulate"] = String(opts.faults.simulate);
  if (opts.faults?.dropAfter != null) headers["X-Debug-Drop-After"] = String(opts.faults.dropAfter);

  let usage: Usage | null = null;
  try {
    let res: Response;
    try {
      res = await (opts.fetchImpl ?? fetch)("/api/chat/completions", {
        method: "POST",
        credentials: "same-origin",
        headers,
        body: JSON.stringify(body),
        signal: opts.signal,
      });
    } catch (e) {
      if (isAbort(e) || opts.signal.aborted) throw e;
      throw unreachable(opts.requestId);
    }
    if (!res.ok) throw await errorFromResponse(res, opts.requestId);
    if (!res.body) throw new ApiError("stream_interrupted", 0, "Stream ended unexpectedly", opts.requestId, true);

    const headerId = res.headers.get("X-Request-ID");
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    const parser = createSseParser();
    let firstToken = false;

    try {
      for (;;) {
        let chunk: ReadableStreamReadResult<Uint8Array>;
        try {
          chunk = await reader.read();
        } catch (e) {
          if (isAbort(e) || opts.signal.aborted) throw e;
          throw new ApiError("stream_interrupted", 0, "Connection lost during stream", headerId ?? opts.requestId, true);
        }
        const { done, value } = chunk;
        const events = parser.feed(done ? decoder.decode() : decoder.decode(value, { stream: true }));
        for (const ev of events) {
          if (ev.data === "[DONE]") return { outcome: "done", usage };
          let payload: {
            choices?: { delta?: { content?: string } }[];
            usage?: Usage;
          } | null;
          try {
            payload = JSON.parse(ev.data);
          } catch {
            continue;
          }
          const err = errorFromEnvelope(payload, headerId, opts.requestId);
          if (err) throw err;
          const text = payload?.choices?.[0]?.delta?.content;
          if (text) {
            if (!firstToken) {
              firstToken = true;
              opts.onFirstToken?.();
            }
            opts.onDelta(text);
          }
          if (payload?.usage) usage = payload.usage;
        }
        if (done) break;
      }
      throw new ApiError("stream_interrupted", 0, "Stream ended before completion", headerId ?? opts.requestId, true);
    } finally {
      reader.cancel().catch(() => {});
    }
  } catch (e) {
    if (isAbort(e) || opts.signal.aborted) return { outcome: "stopped", usage: null };
    throw e;
  }
}
