import type { paths } from "./generated";
import type { createApiClient } from "./client";

type Health =
  paths["/healthz"]["get"]["responses"][200]["content"]["application/json"];
type Ready =
  paths["/readyz"]["get"]["responses"][200]["content"]["application/json"];

function decodeHealth(value: unknown): Health {
  if (
    !value ||
    typeof value !== "object" ||
    !("status" in value) ||
    value.status !== "ok"
  ) {
    throw new Error("Invalid health response");
  }
  return { status: value.status };
}

export function createHealthApi(client: ReturnType<typeof createApiClient>) {
  return {
    health: (signal?: AbortSignal): Promise<Health> =>
      client.request({
        path: "/healthz" satisfies keyof paths,
        decode: decodeHealth,
        signal,
      }),
    ready: (signal?: AbortSignal): Promise<Ready> =>
      client.request({
        path: "/readyz" satisfies keyof paths,
        decode: decodeHealth,
        signal,
      }),
  };
}
