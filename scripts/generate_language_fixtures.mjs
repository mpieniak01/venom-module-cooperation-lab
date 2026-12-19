/**
 * Offline W1 fixture compiler. Supply a separate installation of
 * @toon-format/toon@4.4.0, with node_modules directly below the prefix.
 *
 * node scripts/generate_language_fixtures.mjs /path/to/prefix < cases.json > fixtures.json
 *
 * stdin  {"case_id":[{...original},{...flip}], ...}
 * stdout {"case_id":[{"lib_toon":"...","lib_json":"..."}, {...}], ...}
 * Each reference can also be an array of records.
 * Each pair retains its input order. Nothing is printed until all checks pass.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const prefix = process.argv[2];
assert(prefix && process.argv.length === 3, "Expected a TOON installation prefix");
const root = resolve(prefix, "node_modules/@toon-format/toon");
const manifest = JSON.parse(readFileSync(resolve(root, "package.json"), "utf8"));
assert.equal(manifest.name, "@toon-format/toon");
assert.equal(manifest.version, "4.4.0", "Expected @toon-format/toon@4.4.0");
const { encode, decode } = await import(pathToFileURL(resolve(root, "dist/index.mjs")));

function isObject(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function compile(value) {
  assert(
    isObject(value) || (Array.isArray(value) && value.every(isObject)),
    "Expected an object or an array of records for each reference",
  );
  const lib_toon = encode(value);
  const lib_json = JSON.stringify(value);
  assert.deepStrictEqual(decode(lib_toon, { strict: true }), value);
  assert.deepStrictEqual(JSON.parse(lib_json), value);
  return { lib_toon, lib_json };
}

const cases = JSON.parse(readFileSync(0, "utf8"));
assert(isObject(cases) && Object.keys(cases).length, "Expected a nonempty case map");
const fixtures = Object.entries(cases).map(([id, pair]) => {
  assert(id && Array.isArray(pair) && pair.length === 2, "Expected a named pair");
  return [id, pair.map(compile)];
});
console.log(JSON.stringify(Object.fromEntries(fixtures), null, 2));
