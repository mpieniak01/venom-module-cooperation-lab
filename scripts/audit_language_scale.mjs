// Offline audit of sender messages in a completed W1 scale export.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { isDeepStrictEqual } from "node:util";

const root = resolve(process.argv[2], "node_modules/@toon-format/toon");
assert.equal(JSON.parse(readFileSync(resolve(root, "package.json"))).version, "4.4.0");
const { decode } = await import(pathToFileURL(resolve(root, "dist/index.mjs")));
const fixtures = JSON.parse(readFileSync(new URL(
  "../venom_module_cooperation_lab/language/fixtures.json", import.meta.url,
)));
const run = JSON.parse(readFileSync(0, "utf8"));
assert.equal(run.status, "completed");
const byKey = (rows) => [...rows].sort((a, b) => String(a?.key).localeCompare(String(b?.key)));
const audit = [];
for (const step of run.steps) {
  if (step.role !== "A" || !["toon", "compact_json", "hybrid_toon"].includes(step.variant)) continue;
  assert(/^scale_(3|10|25|50)$/.test(step.case));
  const result = run.results[step.id];
  const target = JSON.parse(fixtures[step.case][0].lib_json);
  const row = {
    id: step.id, model: run.identities[step.model].artifact, variant: step.variant,
    case: step.case, parsed: false, complete: false, ordered: false, error: result.error,
  };
  audit.push(row);
  if (result.error || !result.text.trim()) continue;
  let data;
  try {
    data = step.variant === "compact_json"
      ? JSON.parse(result.text)
      : decode(result.text, { strict: true });
  } catch {
    continue;
  }
  row.parsed = true;
  if (!Array.isArray(data?.rows) || Object.keys(data).length !== 1) continue;
  row.complete = isDeepStrictEqual(byKey(data.rows), byKey(target.rows));
  row.ordered = isDeepStrictEqual(data, target);
}
assert(audit.length, "No structured scale messages");
console.log(JSON.stringify(audit, null, 2));
