import { describe, expect, it, vi } from "vitest";
import { createApiClient } from "./client";

const base = new URL("https://example.test/api/");
const decode = (data: unknown): string => {
  if (typeof data !== "string") throw new Error("Invalid");
  return data;
};

describe("API transport", () => {
  it("uses a typed decoder and scoped URL", async () => {
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValue(new Response(JSON.stringify("ok")));
    const api = createApiClient(base, fetcher, () => true);
    await expect(api.request({ path: "test", decode })).resolves.toBe("ok");
    expect(fetcher.mock.calls[0]?.[0].toString()).toBe(
      "https://example.test/api/test",
    );
  });

  it("rejects offline, escaping paths and abort without fetching", async () => {
    const fetcher = vi.fn<typeof fetch>();
    const api = createApiClient(base, fetcher, () => false);
    await expect(api.request({ path: "test", decode })).rejects.toMatchObject({
      kind: "offline",
    });
    await expect(
      api.request({ path: "../private", decode }),
    ).rejects.toBeInstanceOf(TypeError);
    await expect(
      api.request({ path: "https://evil.test", decode }),
    ).rejects.toBeInstanceOf(TypeError);
    await expect(
      api.request({ path: "test", decode, signal: AbortSignal.abort() }),
    ).rejects.toMatchObject({ kind: "aborted" });
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("normalizes HTTP, invalid response and network failures", async () => {
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(new Response("secret", { status: 503 }))
      .mockResolvedValueOnce(new Response("{}"))
      .mockRejectedValueOnce(new Error("network"));
    const api = createApiClient(base, fetcher, () => true);
    await expect(api.request({ path: "test", decode })).rejects.toMatchObject({
      kind: "http",
      status: 503,
    });
    await expect(api.request({ path: "test", decode })).rejects.toMatchObject({
      kind: "invalid-response",
    });
    await expect(api.request({ path: "test", decode })).rejects.toMatchObject({
      kind: "network",
    });
  });

  it("preserves validated server error details and correlation ID", async () => {
    const error = {
      code: "dependency_unavailable",
      message: "Database unavailable",
      request_id: "request-1",
    };
    const fetcher = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(JSON.stringify({ error }), {
        status: 503,
        headers: { "X-Request-ID": "request-1" },
      }),
    );
    const api = createApiClient(base, fetcher, () => true);
    const pending = api.request({ path: "readyz", decode });
    await expect(pending).rejects.toMatchObject({
      kind: "http",
      status: 503,
      serverError: error,
      requestId: "request-1",
    });
  });

  it("ignores malformed and inconsistent error envelopes", async () => {
    const fetcher = vi
      .fn<typeof fetch>()
      .mockResolvedValueOnce(
        new Response(JSON.stringify({ error: { code: 3 } }), {
          status: 500,
          headers: { "X-Request-ID": "known" },
        }),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            error: { code: "test", message: "test", request_id: "different" },
          }),
          { status: 500, headers: { "X-Request-ID": "known" } },
        ),
      );
    const api = createApiClient(base, fetcher, () => true);
    for (let i = 0; i < 2; i++) {
      const pending = api.request({ path: "test", decode });
      await expect(pending).rejects.toMatchObject({
        kind: "http",
        status: 500,
        serverError: undefined,
        requestId: "known",
      });
    }
  });
});

it("bounds a stalled Telegram operation without replaying it", async () => {
  vi.useFakeTimers();
  try {
    const fetcher = vi
      .fn<typeof fetch>()
      .mockImplementation(
        (_url, init) =>
          new Promise((_resolve, reject) =>
            init?.signal?.addEventListener("abort", () =>
              reject(new Error("timeout")),
            ),
          ),
      );
    const api = createApiClient(base, fetcher, () => true);
    const rejected = expect(
      api.request({
        path: "/registration/telegram-connection/attempt",
        method: "POST",
        body: {},
        decode,
      }),
    ).rejects.toMatchObject({ kind: "network" });
    await vi.advanceTimersByTimeAsync(10000);
    await rejected;
    expect(fetcher).toHaveBeenCalledOnce();
  } finally {
    vi.useRealTimers();
  }
});

it.each(["state", "university-account", "academic-group", "preparation"])(
  "bounds stalled registration/%s and cancels the underlying fetch",
  async (path) => {
    vi.useFakeTimers();
    try {
      const fetcher = vi
        .fn<typeof fetch>()
        .mockImplementation(
          (_url, init) =>
            new Promise((_resolve, reject) =>
              init?.signal?.addEventListener("abort", () =>
                reject(new Error("aborted")),
              ),
            ),
        );
      const api = createApiClient(base, fetcher, () => true);
      const error = expect(
        api.request({ path: "/registration/" + path, decode }),
      ).rejects.toMatchObject({ kind: "network" });
      await vi.advanceTimersByTimeAsync(10000);
      await error;
      expect(fetcher).toHaveBeenCalledOnce();
      expect(fetcher.mock.calls[0]?.[1]?.signal?.aborted).toBe(true);
    } finally {
      vi.useRealTimers();
    }
  },
);

it("recovers a transient 503 on a progress read but never repeats a save", async () => {
  const fetcher = vi
    .fn<typeof fetch>()
    .mockResolvedValueOnce(Response.json({}, { status: 503 }))
    .mockResolvedValueOnce(Response.json("fresh"))
    .mockResolvedValueOnce(Response.json({}, { status: 503 }));
  const api = createApiClient(base, fetcher, () => true);
  await expect(
    api.request({ path: "registration/preparation", decode }),
  ).resolves.toBe("fresh");
  await expect(
    api.request({
      path: "registration/university-account",
      method: "PUT",
      body: {},
      decode,
    }),
  ).rejects.toMatchObject({ status: 503 });
  expect(fetcher).toHaveBeenCalledTimes(3);
});
