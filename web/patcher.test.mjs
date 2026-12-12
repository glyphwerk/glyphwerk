// Number format and reference-interop checks for web/patcher.js.
//
// The byte vectors come from the reference encoding of Alcaro's libbps
// (`decodenum`/`writenum`): bit 7 marks the *last* byte, and every byte that
// continues carries the remaining value minus one. LEB128, which this module
// used before, uses bit 7 the other way round and cannot read a real patch.
import assert from "node:assert/strict";
import fs from "node:fs";
import { applyBps, crc32, isLegacyBps, parseBpsHeader, readVarint } from "./patcher.js";

const VECTORS = [
  [[0x80], 0],
  [[0x81], 1],
  [[0xff], 127],
  [[0x00, 0x80], 128],
  [[0x7f, 0x80], 255],
  [[0x2c, 0x81], 300],
  [[0x00, 0x7f, 0x7e, 0x8e], 33_554_432],
];

for (const [bytes, expected] of VECTORS) {
  const [value, pos] = readVarint(Uint8Array.from(bytes), 0);
  assert.equal(value, expected, `readVarint(${bytes.map((b) => b.toString(16))})`);
  assert.equal(pos, bytes.length, "the reader consumes exactly the encoded bytes");
}

// The same number in LEB128 must not be accepted: 0x80 is a terminator here,
// not a continuation. This is the regression that made a 32 MiB ROM look empty.
assert.deepEqual(readVarint(Uint8Array.from([0x80, 0x80, 0x80, 0x10]), 0), [0, 1]);

function enc(value) {
  const out = [];
  for (;;) {
    out.push(value & 0x7f);
    value = Math.floor(value / 128);
    if (value === 0) {
      out[out.length - 1] |= 0x80;
      return out;
    }
    value -= 1;
  }
}

function le32(value) {
  return [value & 0xff, (value >>> 8) & 0xff, (value >>> 16) & 0xff, (value >>> 24) & 0xff];
}

function buildPatch(source, target, metadata = "") {
  const meta = new TextEncoder().encode(metadata);
  const bytes = [
    0x42, 0x50, 0x53, 0x31, // BPS1
    ...enc(source.length),
    ...enc(target.length),
    ...enc(meta.length),
    ...meta,
    ...enc(((target.length - 1) << 2) | 1), // one TargetRead over the whole file
    ...target,
  ];
  const withChecksums = [...bytes, ...le32(crc32(Uint8Array.from(source))), ...le32(crc32(Uint8Array.from(target)))];
  return Uint8Array.from([...withChecksums, ...le32(crc32(Uint8Array.from(withChecksums)))]);
}

const source = new Uint8Array(0);
const target = Uint8Array.from({ length: 300 }, (_, i) => (i * 37) & 0xff);
const patch = buildPatch(source, target, '{"id":"unit"}');

const header = parseBpsHeader(patch);
assert.equal(header.sourceSize, 0);
assert.equal(header.targetSize, 300);
assert.equal(header.metadata, '{"id":"unit"}');
assert.deepEqual(applyBps(source, patch), target);

// A wrong base and a damaged patch are rejected instead of silently applied.
assert.throws(() => applyBps(Uint8Array.from([1]), patch), /Falsche Basis-ROM/);
const damaged = patch.slice();
damaged[30] ^= 0xff;
assert.throws(() => applyBps(source, damaged), /beschädigt/);
assert.throws(() => applyBps(source, patch.slice(0, patch.length - 1)));

// Interop: this patch was written by Alcaro's libbps (Floating IPS), not by
// Glyphwerk. It contains a TargetCopy that repeats a byte run past the output
// written so far; the browser patcher must apply it byte-exactly.
const fixture = (name) => new Uint8Array(fs.readFileSync(new URL(`../tests/fixtures/bps/${name}`, import.meta.url)));
assert.deepEqual(applyBps(fixture("base.bin"), fixture("flips_linear.bps.bin")), fixture("target.bin"));

// Patches from Glyphwerk's writer before #89 (LEB128 numbers) exist in the wild:
// they still apply here, and isLegacyBps tells them apart without any ROM.
function leb(value) {
  const out = [];
  for (;;) {
    const byte = value & 0x7f;
    value = Math.floor(value / 128);
    if (value === 0) {
      out.push(byte);
      return out;
    }
    out.push(byte | 0x80);
  }
}
const BASE = Uint8Array.from({ length: 512 }, (_, i) => i & 0xff);
const LIT = new TextEncoder().encode("Glyphwerk".repeat(20)); // 180 bytes: a two-byte action header
const TARGET = Uint8Array.from([...BASE.slice(0, 100), ...LIT, ...BASE.slice(400, 450), ...BASE.slice(0, 20), ...BASE.slice(350)]);
const META = new TextEncoder().encode('{"name":"Probe"}');
const oldBody = [
  ...leb(((100 - 1) << 2) | 0), // SourceRead 100
  ...leb(((LIT.length - 1) << 2) | 1), ...LIT, // TargetRead
  ...leb(((50 - 1) << 2) | 2), ...leb(400 << 1), // SourceCopy 50 from +400
  ...leb(((20 - 1) << 2) | 2), ...leb((450 << 1) | 1), // SourceCopy 20 from -450
  ...leb(((162 - 1) << 2) | 0), // SourceRead 162
];
const oldHead = [0x42, 0x50, 0x53, 0x31, ...leb(BASE.length), ...leb(TARGET.length), ...leb(META.length), ...META, ...oldBody,
  ...le32(crc32(BASE)), ...le32(crc32(TARGET))];
const legacy = Uint8Array.from([...oldHead, ...le32(crc32(Uint8Array.from(oldHead)))]);
assert.equal(isLegacyBps(legacy), true);
assert.equal(isLegacyBps(patch), false);
assert.equal(isLegacyBps(fixture("flips_linear.bps.bin")), false);
assert.equal(parseBpsHeader(legacy, { legacy: true }).metadata, '{"name":"Probe"}');
assert.deepEqual(applyBps(BASE, legacy), TARGET);
const otherRom = BASE.slice();
otherRom[511] ^= 1;
assert.throws(() => applyBps(otherRom, legacy), /CRC32.*vor #89/);
assert.throws(() => applyBps(BASE.slice(0, 100), legacy), /Falsche Basis-ROM: Patch erwartet 512 Byte.*vor #89/);

process.stdout.write(`ok ${VECTORS.length} vectors, roundtrip, flips interop and pre-#89 patches\n`);
