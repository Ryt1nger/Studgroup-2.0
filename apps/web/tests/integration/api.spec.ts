import { expect, test, type Page } from "@playwright/test";

async function callApi(page: Page, operation: "health" | "ready" | "missing") {
  return page.evaluate(async (operation) => {
    const clientPath = "/src/shared/api/client.ts";
    const healthPath = "/src/shared/api/health.ts";
    const configPath = "/src/shared/config/env.ts";
    const { createApiClient, ApiFailure } = (await import(
      clientPath
    )) as typeof import("../../src/shared/api/client");
    const { createHealthApi } = (await import(
      healthPath
    )) as typeof import("../../src/shared/api/health");
    const { getApiBase } = (await import(
      configPath
    )) as typeof import("../../src/shared/config/env");
    let header: string | null = null;
    let requestPath: string | undefined;
    const transport: typeof fetch = async (input, init) => {
      requestPath = new URL(String(input)).pathname;
      const response = await fetch(input, init);
      header = response.headers.get("X-Request-ID");
      return response;
    };
    const client = createApiClient(getApiBase(), transport);
    const api = createHealthApi(client);
    try {
      const data =
        operation === "missing"
          ? await client.request({
              path: "nonexistent-integration-resource",
              decode: (data) => data,
            })
          : await api[operation]();
      return { data, header, requestPath };
    } catch (error) {
      if (!(error instanceof ApiFailure)) throw error;
      return {
        kind: error.kind,
        status: error.status,
        serverError: error.serverError,
        requestId: error.requestId,
        header,
        requestPath,
      };
    }
  }, operation);
}

test("healthy backend returns typed health and readiness over the local proxy", async ({
  page,
}) => {
  await page.goto("/");
  for (const [operation, path] of [
    ["health", "/api/healthz"],
    ["ready", "/api/readyz"],
  ] as const) {
    expect(await callApi(page, operation)).toMatchObject({
      data: { status: "ok" },
      header: expect.stringMatching(/^[0-9a-f-]{36}$/i),
      requestPath: path,
    });
  }
});

test("healthy backend returns actual structured HTTP error", async ({
  page,
}) => {
  await page.goto("/");
  const result = await callApi(page, "missing");
  expect(result).toMatchObject({
    kind: "http",
    status: 404,
    serverError: {
      code: "not_found",
      message: "Resource not found",
      request_id: result.header,
    },
    requestId: result.header,
  });
  expect(result.header).toMatch(/^[0-9a-f-]{36}$/i);
});

test("healthy backend request recovers after offline without fake response", async ({
  page,
  context,
}) => {
  await page.goto("/");
  expect(await callApi(page, "ready")).toMatchObject({
    data: { status: "ok" },
  });
  await context.setOffline(true);
  expect(await page.evaluate(() => navigator.onLine)).toBe(false);
  await expect(
    page.getByText("Нет подключения к сети. Проверьте соединение."),
  ).toHaveCount(0);
  expect(await callApi(page, "ready")).toMatchObject({
    kind: "offline",
    header: null,
  });
  await context.setOffline(false);
  expect(await page.evaluate(() => navigator.onLine)).toBe(true);
  await expect(
    page.getByText("Нет подключения к сети. Проверьте соединение."),
  ).toHaveCount(0);
  expect(await callApi(page, "ready")).toMatchObject({
    data: { status: "ok" },
  });
});

test("database outage returns real 503 while liveness stays healthy", async ({
  page,
}) => {
  await page.goto("/");
  expect(await callApi(page, "health")).toMatchObject({
    data: { status: "ok" },
  });
  const result = await callApi(page, "ready");
  expect(result).toMatchObject({
    kind: "http",
    status: 503,
    serverError: {
      code: "dependency_unavailable",
      message: "Database unavailable",
      request_id: result.header,
    },
    requestId: result.header,
  });
  expect(result.header).toMatch(/^[0-9a-f-]{36}$/i);
});

test("injected server fault returns real backend 500 without exception details", async ({
  page,
}) => {
  await page.goto("/");
  const result = await callApi(page, "ready");
  expect(result).toMatchObject({
    kind: "http",
    status: 500,
    serverError: {
      code: "internal_error",
      message: "Internal server error",
      request_id: result.header,
    },
    requestId: result.header,
  });
  expect(result.header).toMatch(/^[0-9a-f-]{36}$/i);
  expect(JSON.stringify(result)).not.toContain("synthetic-secret");
});
