import { expect, it } from "vitest";
import { currentLaunchProof } from "./launchProof";

const raw = "user=%7B%22id%22%3A1%7D&auth_date=123&hash=example";
const field = "tgWebAppData=" + encodeURIComponent(raw);
it("preserves signed bytes through one layer of fragment decoding", () => {
  expect(currentLaunchProof("#tgWebAppPlatform=tdesktop&" + field)).toBe(raw);
});
it.each([
  "",
  "#user=1",
  "#" + field + "&" + field,
  "#tgWebAppData=user%3D1",
  "#" + field + "%26hash%3Dduplicate",
])("does not recover ambiguous or incomplete launch data %s", (hash) => {
  expect(currentLaunchProof(hash)).toBeUndefined();
});
