import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const packs = JSON.parse(readFileSync(0, "utf8"));
assert.equal(packs.length, 1, "Expected one npm tarball");

const manifest = JSON.parse(readFileSync(new URL("../package.json", import.meta.url), "utf8"));
const [pack] = packs;
assert.equal(pack.version, manifest.version);
const files = new Set(pack.files.map(({ path }) => path));
for (const file of ["LICENSE", "README.md", "LOOP_PROTOCOL.md", "package.json", manifest.exports.slice(2),
  "skills/loop-engineering/SKILL.md", "skills/loop-engineering/scripts/rve_kernel.py"]) {
  assert.ok(files.has(file), "Missing from npm tarball: " + file);
}
console.log("npm tarball contains the runtime, protocol, documentation, and license.");
