import type { components } from "./generated";

export type ServerError = components["schemas"]["ErrorDetail"];

function decodeServerError(value: unknown): ServerError | undefined {
  if (!value || typeof value !== "object" || !("error" in value)) return;
  const detail = value.error;
  if (!detail || typeof detail !== "object") return;
  if (
    !("code" in detail) ||
    typeof detail.code !== "string" ||
    !("message" in detail) ||
    typeof detail.message !== "string" ||
    !("request_id" in detail) ||
    typeof detail.request_id !== "string"
  )
    return;
  return {
    code: detail.code,
    message: detail.message,
    request_id: detail.request_id,
  };
}

export type ApiFailureKind =
  | "offline"
  | "network"
  | "http"
  | "invalid-response"
  | "aborted";

export class ApiFailure extends Error {
  constructor(
    public readonly kind: ApiFailureKind,
    public readonly status?: number,
    public readonly serverError?: ServerError,
    public readonly requestId?: string,
  ) {
    super(kind);
    this.name = "ApiFailure";
  }
}

export interface ApiRequest<T> {
  readonly path: string;
  readonly method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  readonly body?: unknown;
  readonly headers?: HeadersInit;
  readonly signal?: AbortSignal;
  // Operation adapters decode untrusted response data against generated types.
  readonly decode: (data: unknown) => T;
}

export function createApiClient(
  base: URL,
  transport: typeof fetch = fetch,
  online: () => boolean = () => navigator.onLine,
) {
  const apiBase = new URL(base);
  if (!apiBase.pathname.endsWith("/")) apiBase.pathname += "/";
  return {
    async request<T>(request: ApiRequest<T>): Promise<T> {
      // Only relative paths scoped to the configured API; no credential redirects.
      const path = request.path.replace(/^\//, "");
      if (
        /^[a-z][a-z\d+.-]*:/i.test(path) ||
        path.startsWith("/") ||
        path.includes("\\")
      ) {
        throw new TypeError("Invalid API path");
      }
      const url = new URL(path, apiBase);
      if (
        url.origin !== apiBase.origin ||
        !url.pathname.startsWith(apiBase.pathname)
      ) {
        throw new TypeError("API path escapes base");
      }
      if (request.signal?.aborted) throw new ApiFailure("aborted");
      if (!online()) throw new ApiFailure("offline");
      const headers = new Headers(request.headers);
      headers.set("Accept", "application/json");
      if (request.body !== undefined)
        headers.set("Content-Type", "application/json");
      // Preserve the host cancellation reason. A stalled Telegram API request
      // is a network failure, never permission to replay a write.
      const telegram = path.startsWith("registration/telegram-connection");
      const bounded =
        telegram ||
        [
          "registration/state",
          "registration/university-account",
          "registration/profile",
          "registration/academic-group",
          "registration/preparation",
          "registration/complete",
        ].includes(path);
      const deadline = bounded ? new AbortController() : undefined;
      const cancel = () => deadline?.abort();
      // A save includes preflight and commit. Progress can use the full
      // server request budget. A timeout never authorizes replaying a write.
      const progress = [
        "registration/state",
        "registration/preparation",
      ].includes(path);
      const account = path === "registration/university-account";
      const limit =
        account && request.method && request.method !== "GET"
          ? 18000
          : telegram ||
              progress ||
              account ||
              path === "registration/complete" ||
              path === "registration/academic-group"
            ? 10000
            : 6000;
      const timer = deadline ? setTimeout(cancel, limit) : undefined;
      if (deadline)
        request.signal?.addEventListener("abort", cancel, { once: true });
      try {
        let response: Response;
        try {
          const send = () =>
            transport(url, {
              method: request.method ?? "GET",
              headers,
              body:
                request.body === undefined
                  ? undefined
                  : JSON.stringify(request.body),
              signal: deadline?.signal ?? request.signal,
              credentials: "same-origin",
              redirect: "error",
              cache: "no-store",
            });
          response = await send();
          // Only repeat a read, within the original timeout and host signal.
          if (
            progress &&
            (request.method ?? "GET") === "GET" &&
            request.body === undefined &&
            response.status === 503 &&
            !response.headers.has("Retry-After")
          ) {
            await response.body?.cancel().catch(() => undefined);
            await new Promise<void>((resolve) => setTimeout(resolve, 350));
            if (deadline?.signal.aborted || !online())
              throw new Error("cancelled");
            response = await send();
          }
        } catch {
          throw new ApiFailure(
            request.signal?.aborted
              ? "aborted"
              : online()
                ? "network"
                : "offline",
          );
        }
        const requestId = response.headers.get("X-Request-ID") ?? undefined;
        if (!response.ok) {
          let detail: ServerError | undefined;
          try {
            detail = decodeServerError(await response.json());
          } catch {
            if (request.signal?.aborted) throw new ApiFailure("aborted");
            // Non-JSON proxy errors have no server envelope. Never expose raw body.
          }
          if (detail && requestId && detail.request_id !== requestId)
            detail = undefined;
          throw new ApiFailure(
            "http",
            response.status,
            detail,
            requestId ?? detail?.request_id,
          );
        }
        try {
          const data: unknown =
            response.status === 204 ? undefined : await response.json();
          return request.decode(data);
        } catch {
          throw new ApiFailure(
            request.signal?.aborted
              ? "aborted"
              : deadline?.signal.aborted
                ? "network"
                : "invalid-response",
            response.status,
            undefined,
            requestId,
          );
        }
      } finally {
        clearTimeout(timer);
        if (deadline) request.signal?.removeEventListener("abort", cancel);
      }
    },
  };
}
