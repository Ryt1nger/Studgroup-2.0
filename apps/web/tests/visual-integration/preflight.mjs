import { execFileSync } from "node:child_process";
import process from "node:process";

const base = "ba07a77a6a244859e990a3c6e9e617193df1dca8";
const scopes = [
  /^(apps\/web\/REGISTRATION_UI_INTERFACES\.md|apps\/web\/src\/features\/registration\/(NameStep\.tsx|ui\/.+)|apps\/web\/tests\/integration\/(motion\.spec\.ts|registration(?:-fixture\.tsx|\.spec\.ts)))$/,
  /^apps\/web\/(src\/features\/registration\/academic\/.+|tests\/integration\/academic(?:-fixture\.tsx|\.html|\.spec\.ts))$/,
  /^apps\/web\/(src\/features\/registration\/completion\/.+|tests\/integration\/completion(?:-fixture\.tsx|\.html|\.spec\.ts))$/,
];

function git(...args) {
  return execFileSync("git", args, { encoding: "utf8" });
}

// Do not fetch or resolve branch names. Approval is external to this script.
const shas = process.argv.slice(2);
if (
  shas.length !== 3 ||
  shas.some((sha) => !/^[0-9a-f]{40}$/.test(sha)) ||
  new Set(shas).size !== 3
) {
  throw new Error("Supply three distinct accepted SHA01 SHA02 SHA03 values");
}
const owners = new Map();
const blockers = [];
for (const [index, sha] of shas.entries()) {
  const agent = "0" + (index + 1);
  if (git("rev-parse", "--verify", sha + "^{commit}").trim() !== sha) {
    throw new Error("Not an exact commit: " + agent);
  }
  git("merge-base", "--is-ancestor", base, sha);
  const paths = git("diff", "--name-only", "--no-renames", "-z", base, sha)
    .split("\0")
    .filter(Boolean);
  if (!paths.length) blockers.push("Empty agent diff: " + agent);
  for (const path of paths) {
    if (!scopes[index]?.test(path)) {
      blockers.push("Unexpected scope for agent " + agent + ": " + path);
    }
    const previous = owners.get(path);
    if (previous) {
      blockers.push("Collision " + previous + "/" + agent + ": " + path);
    }
    owners.set(path, agent);
  }
  process.stdout.write("Agent " + agent + ": " + paths.length + " paths\n");
}
if (blockers.length) {
  process.stderr.write(blockers.join("\n") + "\n");
  process.exitCode = 1;
} else {
  process.stdout.write(
    "Path preflight passed. No merge or approval granted.\n",
  );
}
