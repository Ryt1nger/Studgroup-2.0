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
  // A generated contract adapter supplies validation once OpenAPI is available.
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
      let response: Response;
      try {
        response = await transport(url, {
          method: request.method ?? "GET",
          headers,
          body:
            request.body === undefined
              ? undefined
              : JSON.stringify(request.body),
          signal: request.signal,
          credentials: "same-origin",
          redirect: "error",
          cache: "no-store",
        });
      } catch {
        throw new ApiFailure(
          request.signal?.aborted
            ? "aborted"
            : online()
              ? "network"
              : "offline",
        );
      }
      if (!response.ok) throw new ApiFailure("http", response.status);
      try {
        const data: unknown =
          response.status === 204 ? undefined : await response.json();
        return request.decode(data);
      } catch {
        throw new ApiFailure(
          request.signal?.aborted ? "aborted" : "invalid-response",
        );
      }
    },
  };
}
