import { readdir, readFile } from "node:fs/promises";
import { join } from "node:path";
import process from "node:process";

const forbidden = [
  "identity-profile-test-v1",
  "syntheticLaunch",
  "test_consent",
  "Согласен на тест",
  "registration-test",
  "studgroup.test",
  "/auth/telegram",
  "registration-live.html",
];
const root = process.argv[2];
if (!root) throw new Error("Provide production build directory");
let files = 0;
async function scan(dir) {
  for (const entry of await readdir(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) await scan(path);
    else {
      files++;
      const data = await readFile(path);
      for (const marker of forbidden) {
        if (path.includes(marker) || data.includes(marker)) {
          throw new Error("Synthetic auth marker in production: " + marker);
        }
      }
    }
  }
}
await scan(root);
if (!files) throw new Error("Empty production bundle");
process.stdout.write("Production bundle clean: " + files + " files checked\n");
