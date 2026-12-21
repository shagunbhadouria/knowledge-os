/**
 * API client for the OmniRAG API — Blueprint 2.4 contract only.
 *
 * Base URL: VITE_API_URL, default http://localhost:3001/api/v1.
 * Auth: bearer token kept in localStorage under `auth_token`.
 *
 * Standard response envelope (Blueprint 2.4, Rule R-28):
 *   { success: true,  data: T,    error: null,      meta: { version, request_id, timestamp } }
 *   { success: false, data: null, error: { code, message, fields }, meta: { ... } }
 *
 * GET /query/stream is raw SSE (not enveloped). EventSource cannot send an
 * Authorization header, so the stream is read with fetch() + ReadableStream
 * and the bearer header — the token never goes into a query string.
 */

export const API_BASE_URL: string = (
  import.meta.env.VITE_API_URL ?? "http://localhost:3001/api/v1"
).replace(/\/+$/, "");

export const AUTH_TOKEN_KEY = "auth_token";
export const REFRESH_TOKEN_KEY = "refresh_token";

export interface ApiErrorBody {
  code: string;
  message: string;
  fields?: { field: string; message: string }[] | null;
}

export interface ApiMeta {
  version: string;
  request_id: string;
  timestamp: string;
}

export interface ApiEnvelope<T> {
  success: boolean;
  data: T | null;
  error: ApiErrorBody | null;
  meta: ApiMeta;
}

export class ApiRequestError extends Error {
  readonly code: string;
  readonly status: number;

  constructor(code: string, message: string, status: number) {
    super(message);
    this.name = "ApiRequestError";
    this.code = code;
    this.status = status;
  }
}

function addHint(detail: string, hint: string, alreadySaid: RegExp): string {
  return alreadySaid.test(detail) ? detail : `${detail} ${hint}`;
}

/** Turn any thrown value into a message that says what failed and what to do. */
export function formatApiError(error: unknown): string {
  if (error instanceof ApiRequestError) {
    const detail =
      error.code && !error.message.includes(error.code)
        ? `${error.message} (${error.code})`
        : error.message;
    if (error.status === 401) {
      return addHint(detail, "Sign in again, then retry.", /sign in again/i);
    }
    if (error.status === 403) {
      return addHint(
        detail,
        "Ask a workspace admin for access, then retry.",
        /workspace admin/i
      );
    }
    if (error.code === "NETWORK_ERROR" || error.status === 0) {
      return addHint(
        detail,
        "Check that the API server is running, then try again.",
        /api server is running/i
      );
    }
    if (error.status >= 500) {
      return addHint(
        detail,
        "Try again. If it still fails, check the API logs.",
        /try again|api logs/i
      );
    }
    return detail;
  }
  if (error instanceof Error && error.message) return error.message;
  return "The request failed. Check your connection, then try again.";
}

/** Add an action hint to an SSE error event, which arrives as text. */
export function formatStreamError(message: string, code?: string): string {
  const detail =
    code && !message.includes(code) ? `${message} (${code})` : message;
  if (
    code === "UNAUTHORIZED" ||
    code === "TOKEN_EXPIRED" ||
    /401|unauthorized/i.test(message)
  ) {
    return addHint(detail, "Sign in again, then try again.", /sign in again/i);
  }
  if (code === "NETWORK_ERROR" || /Cannot reach/i.test(message)) {
    return addHint(
      detail,
      "Check that the API server is running, then try again.",
      /api server is running/i
    );
  }
  return addHint(
    detail,
    "Try again. If it still fails, check the API logs.",
    /try (the question )?again|api logs/i
  );
}

/* ------------------------------------------------------------------ */
/* Token storage                                                       */
/* ------------------------------------------------------------------ */

export function getStoredToken(): string | null {
  try {
    return localStorage.getItem(AUTH_TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string): void {
  try {
    localStorage.setItem(AUTH_TOKEN_KEY, token);
  } catch {
    // localStorage can be blocked; the token still works for this session.
  }
}

export function clearStoredToken(): void {
  try {
    localStorage.removeItem(AUTH_TOKEN_KEY);
  } catch {
    // ignore
  }
}

export function getStoredRefreshToken(): string | null {
  try {
    return localStorage.getItem(REFRESH_TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setStoredRefreshToken(token: string): void {
  try {
    localStorage.setItem(REFRESH_TOKEN_KEY, token);
  } catch {
    // ignore
  }
}

export function clearStoredRefreshToken(): void {
  try {
    localStorage.removeItem(REFRESH_TOKEN_KEY);
  } catch {
    // ignore
  }
}

/* ------------------------------------------------------------------ */
/* Requests                                                            */
/* ------------------------------------------------------------------ */

export type QueryParams = Record<string, string | number | undefined>;

export interface RequestOptions {
  token?: string | null;
  params?: QueryParams;
  signal?: AbortSignal;
}

function buildUrl(path: string, params?: QueryParams): string {
  const url = `${API_BASE_URL}/${path.replace(/^\/+/, "")}`;
  if (!params) return url;

  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== "") search.set(key, String(value));
  }
  const query = search.toString();
  return query ? `${url}?${query}` : url;
}

function authHeaders(token: string | null | undefined): Headers {
  const headers = new Headers({ Accept: "application/json" });
  const bearer = token ?? getStoredToken();
  if (bearer) headers.set("Authorization", `Bearer ${bearer}`);
  return headers;
}

async function readEnvelope<T>(response: Response): Promise<ApiEnvelope<T>> {
  const text = await response.text();

  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    throw new ApiRequestError(
      "INVALID_RESPONSE",
      `Expected JSON, got: ${text.slice(0, 120) || "(empty body)"}`,
      response.status
    );
  }

  const envelope = parsed as Partial<ApiEnvelope<T>>;
  if (typeof envelope.success !== "boolean") {
    throw new ApiRequestError(
      "INVALID_RESPONSE",
      "Response is not a Blueprint 2.4 envelope (missing `success`).",
      response.status
    );
  }
  return envelope as ApiEnvelope<T>;
}

let refreshPromise: Promise<string | null> | null = null;

async function tryRefreshToken(): Promise<string | null> {
  if (refreshPromise) return refreshPromise;
  refreshPromise = (async () => {
    const rt = getStoredRefreshToken();
    if (!rt) return null;
    try {
      const data = await request<{ token: string; refresh_token: string }>(
        "POST",
        "auth/refresh",
        {},
        { refresh_token: rt }
      );
      if (data?.token) {
        setStoredToken(data.token);
        if (data.refresh_token) setStoredRefreshToken(data.refresh_token);
        return data.token;
      }
      return null;
    } catch {
      clearStoredToken();
      clearStoredRefreshToken();
      return null;
    } finally {
      refreshPromise = null;
    }
  })();
  return refreshPromise;
}

async function request<T>(
  method: "GET" | "POST" | "PUT" | "DELETE",
  path: string,
  options: RequestOptions = {},
  body?: unknown,
  _retried = false
): Promise<T> {
  const headers = authHeaders(options.token);
  const isFormData = typeof FormData !== "undefined" && body instanceof FormData;
  if (body !== undefined && !isFormData) {
    headers.set("Content-Type", "application/json");
  }

  let response: Response;
  try {
    response = await fetch(buildUrl(path, options.params), {
      method,
      headers,
      body:
        body === undefined
          ? undefined
          : isFormData
            ? (body as FormData)
            : JSON.stringify(body),
      signal: options.signal,
    });
  } catch (error) {
    throw new ApiRequestError(
      "NETWORK_ERROR",
      `Cannot reach ${API_BASE_URL}. (${(error as Error).message})`,
      0
    );
  }

  const envelope = await readEnvelope<T>(response);
  const failure = envelope.error;

  const isAuthError =
    response.status === 401 ||
    failure?.code === "TOKEN_EXPIRED" ||
    failure?.code === "UNAUTHORIZED";

  if (isAuthError && !_retried && path !== "auth/refresh" && path !== "auth/logout") {
    const newToken = await tryRefreshToken();
    if (newToken) {
      const retryOptions = { ...options, token: newToken };
      return request<T>(method, path, retryOptions, body, true);
    }
  }

  if (!response.ok || !envelope.success) {
    throw new ApiRequestError(
      failure?.code ?? "HTTP_ERROR",
      failure?.message ?? `${response.status} ${response.statusText}`,
      response.status
    );
  }

  return envelope.data as T;
}

/** Errors are thrown as ApiRequestError so callers can show code + message. */
export function apiGet<T>(path: string, options: RequestOptions = {}): Promise<T> {
  return request<T>("GET", path, options);
}

export function apiPost<T>(
  path: string,
  body: unknown,
  options: RequestOptions = {}
): Promise<T> {
  return request<T>("POST", path, options, body);
}

export function apiPut<T>(
  path: string,
  body: unknown,
  options: RequestOptions = {}
): Promise<T> {
  return request<T>("PUT", path, options, body);
}

/** Multipart upload. The browser sets the boundary for Content-Type. */
export function apiUpload<T>(
  path: string,
  formData: FormData,
  options: RequestOptions = {}
): Promise<T> {
  return request<T>("POST", path, options, formData);
}

/* ------------------------------------------------------------------ */
/* GET /query/stream — raw SSE from Blueprint 2.4                      */
/* ------------------------------------------------------------------ */

export interface Citation {
  source_id?: string;
  source?: string;
  url?: string;
  excerpt?: string;
  snippet?: string;
  confidence?: number;
  [key: string]: unknown;
}

export interface FileUploadAcceptedResponse {
  file_id: string;
  status: string;
}

export interface IngestStatusResponse {
  status: string;
  neo4j_nodes_created: number;
  error_message: string | null;
}

export interface RetrievalContextEvent {
  query_type?: string;
  results_count?: number;
  [key: string]: unknown;
}

export interface AgentStatusEvent {
  agent: string;
  status: "running" | "complete" | string;
  summary?: string;
}

export interface HallucinationCheckEvent {
  claims_checked: number;
  claims_rejected: number;
  support_ratio?: number;
}

export interface WebSource {
  title: string;
  url: string;
  domain: string;
  retrieved_at: string;
}

export interface StreamCompleteEvent {
  answer: string;
  citations: Citation[] | string[];
  confidence: number | null;
  confidence_breakdown: string[] | Record<string, unknown>;
  agents_used: string[];
  stripped_count?: number;
  answer_mode?: string;
  web_sources?: WebSource[];
}

export interface StreamHandlers {
  onToken?: (text: string) => void;
  onAgentStatus?: (event: AgentStatusEvent) => void;
  onRetrievalContext?: (event: RetrievalContextEvent) => void;
  onHallucinationCheck?: (event: HallucinationCheckEvent) => void;
  onComplete?: (event: StreamCompleteEvent) => void;
  onError?: (message: string, code?: string) => void;
}

interface RawEvent {
  event?: string;
  [key: string]: unknown;
}

/**
 * Start a streamed query. Call the returned function to abort.
 *
 * The backend emits `data: {"event": "<type>", ...}` per Blueprint 2.4:
 * retrieval_context, agent_status, token, hallucination_check, complete,
 * done, error.
 */
export function streamQuery(
  question: string,
  token: string | null,
  handlers: StreamHandlers
): () => void {
  const controller = new AbortController();

  void (async () => {
    let response: Response;
    try {
      response = await fetch(
        buildUrl("query/stream", { question }),
        {
          headers: {
            Accept: "text/event-stream",
            ...(token ? { Authorization: `Bearer ${token}` } : {}),
          },
          signal: controller.signal,
        }
      );
    } catch (error) {
      if (!controller.signal.aborted) {
        handlers.onError?.(`Cannot reach ${API_BASE_URL}: ${(error as Error).message}`);
      }
      return;
    }

    if (!response.ok || !response.body) {
      const envelope = await readEnvelope<unknown>(response).catch(() => null);
      handlers.onError?.(
        envelope?.error?.message ?? `Stream failed with HTTP ${response.status}`,
        envelope?.error?.code
      );
      return;
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let sawComplete = false;
    let sawError = false;
    const tracked: StreamHandlers = {
      ...handlers,
      onComplete: (event) => {
        sawComplete = true;
        handlers.onComplete?.(event);
      },
      onError: (message, code) => {
        sawError = true;
        handlers.onError?.(message, code);
      },
    };

    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });

        let boundary = buffer.indexOf("\n\n");
        while (boundary !== -1) {
          const frame = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          dispatchFrame(frame, tracked);
          boundary = buffer.indexOf("\n\n");
        }
      }
      if (!sawComplete && !sawError && !controller.signal.aborted) {
        handlers.onError?.(
          "The answer stream ended before it finished. Try the question again."
        );
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        handlers.onError?.(`Stream interrupted: ${(error as Error).message}`);
      }
    }
  })();

  return () => controller.abort();
}

function dispatchFrame(frame: string, handlers: StreamHandlers): void {
  for (const line of frame.split("\n")) {
    if (!line.startsWith("data:")) continue;

    const payload = line.slice("data:".length).trim();
    if (!payload || payload === "[DONE]") continue;

    let parsed: RawEvent;
    try {
      parsed = JSON.parse(payload) as RawEvent;
    } catch {
      handlers.onToken?.(payload);
      continue;
    }

    switch (parsed.event) {
      case "token":
        handlers.onToken?.(String(parsed.text ?? ""));
        break;
      case "agent_status":
        handlers.onAgentStatus?.({
          agent: String(parsed.agent ?? "agent"),
          status: String(parsed.status ?? "running"),
          summary: parsed.summary as string | undefined,
        });
        break;
      case "retrieval_context":
        handlers.onRetrievalContext?.({
          query_type: parsed.query_type as string | undefined,
          results_count: parsed.results_count as number | undefined,
        });
        break;
      case "hallucination_check":
        handlers.onHallucinationCheck?.({
          claims_checked: Number(parsed.claims_checked ?? 0),
          claims_rejected: Number(parsed.claims_rejected ?? 0),
        });
        break;
      case "complete":
        handlers.onComplete?.({
          answer: String(parsed.answer ?? ""),
          citations: (parsed.citations ?? []) as Citation[],
          confidence:
            parsed.confidence === null || parsed.confidence === undefined
              ? null
              : Number(parsed.confidence),
          confidence_breakdown: (parsed.confidence_breakdown ?? []) as
            | string[]
            | Record<string, unknown>,
          agents_used: (parsed.agents_used ?? []) as string[],
          stripped_count:
            parsed.stripped_count === undefined
              ? undefined
              : Number(parsed.stripped_count),
          answer_mode: String(parsed.answer_mode ?? "graph"),
          web_sources: (parsed.web_sources ?? []) as WebSource[],
        });
        break;
      case "error":
        handlers.onError?.(
          String(parsed.message ?? "Query failed"),
          parsed.code as string | undefined
        );
        break;
      case "done":
      default:
        break;
    }
  }
}
