import { expect, it } from "vitest";
import { parseApiBase } from "./env";

it("normalizes the API base and rejects credentials or insecure URLs", () => {
  const origin = "https://example.test";
  expect(parseApiBase(undefined, origin).href).toBe(origin + "/api/");
  expect(parseApiBase("https://api.example.test/v1", origin).href).toBe(
    "https://api.example.test/v1/",
  );
  expect(() => parseApiBase("http://api.example.test", origin)).toThrow();
  expect(() =>
    parseApiBase("https://name:password@example.test", origin),
  ).toThrow();
});
