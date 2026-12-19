// Read one object per case from stdin. Compare the restricted W1 serializers
// against the official JS implementations outside the runtime.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const prefix = resolve(process.argv[2]);
const requireAt = createRequire(resolve(prefix, "package.json"));
async function library(name, version) {
  const pkg = JSON.parse(readFileSync(resolve(prefix, "node_modules", name, "package.json")));
  assert.equal(pkg.version, version);
  return import(pathToFileURL(requireAt.resolve(name)));
}
const { TRON } = await library("@tron-format/tron", "0.1.3");
const { encode, decode } = await library("@toon-format/toon", "4.4.0");
const cases = JSON.parse(readFileSync(0, "utf8"));
assert(cases.length > 0);
for (const {bench_map, bench_json, bench_toon, bench_tron} of cases) {
  const rows = Object.entries(JSON.parse(bench_map)).map(([key,value]) => ({key,value}));
  assert.equal(bench_json, JSON.stringify({rows}));
  assert.equal(bench_toon, encode({rows}));
  assert.deepEqual(decode(bench_toon, {strict:true}), {rows});
  assert.equal(bench_tron, TRON.stringify({rows}));
  assert.deepEqual(TRON.parse(bench_tron), {rows});
}
console.log(cases.length, "verified maps");
