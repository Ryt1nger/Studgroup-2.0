import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { expect, it } from "vitest";
import { registrationMotion } from "./motion";

it("keeps the logo reveal timing and readiness-independent motion tokens", () => {
  expect([
    registrationMotion.iconAt,
    registrationMotion.wordAt,
    registrationMotion.dockAt,
  ]).toEqual([50, 440, 1180]);
  expect(registrationMotion.dockDuration).toBe(520);
  expect(registrationMotion.revealDuration).toBe(700);
  expect(registrationMotion.exitDuration).toBe(160);
});

it("uses the original unmodified transparent V3 image bytes", () => {
  const digest = (name: string) =>
    createHash("sha256")
      .update(readFileSync(new URL("./assets/" + name, import.meta.url)))
      .digest("hex");
  expect(digest("studgroup-symbol.png")).toBe(
    "e8fb01ca46fa1522eee903dc75fdede97225bf98d8f7a1ab8f701894c853629f",
  );
  expect(digest("studgroup-wordmark.png")).toBe(
    "221c0a1b8ae1e26258813bbb78997e6bf61ef2c0d9fd39d1414ffa28a608c8c6",
  );
});
