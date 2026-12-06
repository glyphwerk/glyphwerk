// Node self-test for web/patcher.js, used by tests/test_release.py.
// Usage: node web/selftest.mjs BASE PATCH [EXPECTED]
import fs from "node:fs";
import { applyBps, parseBpsHeader } from "./patcher.js";

const [basePath, patchPath, expectedPath] = process.argv.slice(2);
if (!basePath || !patchPath) {
  console.error("usage: node selftest.mjs BASE PATCH [EXPECTED]");
  process.exit(2);
}
const base = new Uint8Array(fs.readFileSync(basePath));
const patch = new Uint8Array(fs.readFileSync(patchPath));
const header = parseBpsHeader(patch);
if (header.sourceSize !== base.length) throw new Error("source size mismatch");
const output = applyBps(base, patch);
if (expectedPath) {
  const expected = new Uint8Array(fs.readFileSync(expectedPath));
  if (output.length !== expected.length) throw new Error("length mismatch");
  for (let i = 0; i < output.length; i++) {
    if (output[i] !== expected[i]) throw new Error(`byte mismatch at ${i}`);
  }
}
process.stdout.write(JSON.stringify({ ok: true, size: output.length, metadata: header.metadata }) + "\n");
