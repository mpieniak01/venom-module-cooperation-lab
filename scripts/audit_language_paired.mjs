// node scripts/audit_language_paired.mjs /path/to/toon-prefix < W1-export.json
// Audit a complete three-way W1 comparison, independently of the Python adapter.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { isDeepStrictEqual } from "node:util";

const root = resolve(process.argv[2], "node_modules/@toon-format/toon");
const manifest = JSON.parse(readFileSync(resolve(root, "package.json")));
assert.equal(manifest.name, "@toon-format/toon");
assert.equal(manifest.version, "4.4.0");
const { encode, decode } = await import(pathToFileURL(resolve(root, "dist/index.mjs")));
const fixtures = JSON.parse(readFileSync(new URL(
  "../venom_module_cooperation_lab/language/fixtures.json", import.meta.url,
)));
const run = JSON.parse(readFileSync(0, "utf8"));
assert.equal(run.status, "completed");
const variants = ["paired_map", "paired_toon", "paired_json"];
const { models, cases } = run.config;
assert.deepEqual([...run.config.variants].sort(), [...variants].sort());
assert.deepEqual([...new Set(models)], models);
assert.deepEqual([...new Set(cases)], cases);
assert(models.length && cases.length);

function parseMap(raw, target) {
  let obj;
  try {
    obj = JSON.parse(raw);
  } catch {
    return null;
  }
  if (!obj || typeof obj !== "object" || Array.isArray(obj)) return null;
  const keys = target.rows.map(({ key }) => key);
  assert(keys.every((key) => /^[a-z][a-z0-9_]*$/.test(key)));
  if (!isDeepStrictEqual(Object.keys(obj).sort(), keys.sort())) return null;
  // Flat map with colon-free keys. Detect duplicates hidden by JSON.parse,
  // and reject decimal/exponent spellings even when they evaluate to integers.
  const values = raw.split(":").slice(1);
  if (values.length !== keys.length ||
      !values.every((part) => /^\s*[1-9]\d{0,5}\s*[,}]/.test(part))) return null;
  return { rows: Object.entries(obj).map(([key, value]) => ({ key, value })) };
}

const audit = [];
const senders = run.steps.filter((step) => step.role === "A");
assert.equal(senders.length, models.length * cases.length);
assert.equal(new Set(senders.map((step) => step.id)).size, senders.length);
assert.equal(run.report.rows.length, senders.length * models.length * variants.length);
for (const id of cases) {
  assert(id.startsWith("paired_"));
  const target = JSON.parse(fixtures[id][0].lib_json);
  for (const sender of models) {
    const matches = senders.filter((step) => step.case === id && step.model === sender);
    assert.equal(matches.length, 1, "Expected one shared A per case and sender");
    const source = matches[0].id;
    const { text, messages } = run.results[source];
    assert.equal(typeof text, "string");
    const data = parseMap(text, target);
    const exact = isDeepStrictEqual(data, target);
    assert.deepEqual(messages, data ? {
      paired_map: text,
      paired_toon: encode(data),
      paired_json: JSON.stringify(data),
    } : {}, source);
    if (data) {
      assert.deepEqual(decode(messages.paired_toon, { strict: true }), data);
      assert.deepEqual(JSON.parse(messages.paired_json), data);
    }
    const rows = run.report.rows.filter((row) => row.source === source);
    for (const receiver of models) {
      for (const variant of variants) {
        const group = rows.filter((r) => r.receiver === receiver && r.variant === variant);
        assert.equal(group.length, 1, "Missing or duplicate receiver / variant for " + source);
        const [row] = group;
        assert.equal(row.sender, sender);
        assert.equal(row.case, id);
        assert.equal(row.message, messages[variant] ?? "", source);
        assert.equal(row.map_exact, exact, source);
        assert.equal(row.errors.A, data ? null : "invalid_map", source);
      }
    }
    audit.push({ source, case: id, model: run.identities[sender].artifact,
      valid: Boolean(data), map_exact: exact, deliveries: rows.length });
  }
}
console.log(JSON.stringify(audit, null, 2));
