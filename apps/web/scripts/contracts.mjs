import { readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import process from "node:process";
import openapiTS, { astToString } from "openapi-typescript";

const source = resolve(
  process.env.SG_OPENAPI_PATH || "../../packages/contracts/openapi.json",
);
const output = resolve("src/shared/api/generated.ts");
const ast = await openapiTS(pathToFileURL(source));
const result =
  "// Generated from backend OpenAPI. Do not edit.\n" + astToString(ast);
if (process.argv.includes("--check")) {
  if ((await readFile(output, "utf8")) !== result) {
    throw new Error(
      "Generated API types are stale. Run npm run contracts:generate.",
    );
  }
} else {
  await writeFile(output, result);
}
