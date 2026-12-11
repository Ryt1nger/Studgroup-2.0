import { expect, it } from "vitest";
import { parseApiBase } from "./env";

it("uses the same-origin API prefix without credentials", () => {
  expect(parseApiBase("https://example.test/other").href).toBe(
    "https://example.test/api/",
  );
  expect(parseApiBase("http://127.0.0.1:5173").href).toBe(
    "http://127.0.0.1:5173/api/",
  );
  expect(() => parseApiBase("ftp://example.test")).toThrow();
  expect(() => parseApiBase("https://name:password@example.test")).toThrow();
});
