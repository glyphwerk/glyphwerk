// Glyphwerk web patcher — apply a BPS patch in the browser.
//
// No ROM, save or patch byte ever leaves the device: everything happens in
// memory with the File API. The module has no dependencies and is also usable
// from Node (see selftest.mjs).

const MAGIC = [0x42, 0x50, 0x53, 0x31]; // "BPS1"
const SOURCE_READ = 0;
const TARGET_READ = 1;
const SOURCE_COPY = 2;
const TARGET_COPY = 3;

const CRC_TABLE = (() => {
  const table = new Uint32Array(256);
  for (let n = 0; n < 256; n++) {
    let c = n;
    for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
    table[n] = c >>> 0;
  }
  return table;
})();

export function crc32(bytes) {
  let c = 0xffffffff;
  for (let i = 0; i < bytes.length; i++) c = CRC_TABLE[(c ^ bytes[i]) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

export function readVarint(data, pos) {
  // BPS marks the last byte with bit 7 and adds 1 << shift after every
  // non-final byte. This is not LEB128; see issue #89.
  let value = 0;
  let shift = 1;
  for (;;) {
    if (pos >= data.length) throw new Error("truncated BPS varint");
    const byte = data[pos++];
    value += (byte & 0x7f) * shift;
    if (byte & 0x80) return [value, pos];
    shift *= 128;
    value += shift;
    if (shift > 2 ** 53) throw new Error("BPS varint is too long");
  }
}

export function parseBpsHeader(patch) {
  if (patch.length < 4 || MAGIC.some((b, i) => patch[i] !== b)) throw new Error("not a BPS patch");
  let pos = 4;
  const [sourceSize, p1] = readVarint(patch, pos);
  const [targetSize, p2] = readVarint(patch, p1);
  const [metadataSize, p3] = readVarint(patch, p2);
  pos = p3 + metadataSize;
  const metadata = new TextDecoder().decode(patch.slice(p3, pos));
  const view = new DataView(patch.buffer, patch.byteOffset, patch.byteLength);
  return {
    sourceSize,
    targetSize,
    metadata,
    sourceCrc32: view.getUint32(patch.length - 12, true),
    targetCrc32: view.getUint32(patch.length - 8, true),
    patchCrc32: view.getUint32(patch.length - 4, true),
    bodyStart: pos,
  };
}

/**
 * Apply a BPS patch to the base ROM bytes and verify every checksum.
 * @param {Uint8Array} base
 * @param {Uint8Array} patch
 * @returns {Uint8Array}
 */
export function applyBps(base, patch) {
  const header = parseBpsHeader(patch);
  if (header.sourceSize !== base.length) {
    throw new Error(
      `Falsche Basis-ROM: Patch erwartet ${header.sourceSize} Byte, Datei hat ${base.length} Byte.`,
    );
  }
  if (crc32(base) !== header.sourceCrc32) {
    throw new Error("Die Basis-ROM ist nicht die Datei, für die dieser Patch gebaut wurde (CRC32).");
  }
  if (crc32(patch.slice(0, patch.length - 4)) !== header.patchCrc32) {
    throw new Error("Der Patch ist beschädigt (CRC32 des Patches).");
  }

  const output = new Uint8Array(header.targetSize);
  let outPos = 0;
  let pos = header.bodyStart;
  let sourceOffset = 0;
  let targetOffset = 0;
  const bodyEnd = patch.length - 12;

  while (pos < bodyEnd) {
    const [raw, next] = readVarint(patch, pos);
    pos = next;
    const length = (raw >>> 2) + 1;
    const mode = raw & 3;
    if (outPos + length > output.length) throw new Error("Patch schreibt über das Ziel hinaus.");
    if (mode === SOURCE_READ) {
      output.set(base.subarray(outPos, outPos + length), outPos);
      outPos += length;
    } else if (mode === TARGET_READ) {
      output.set(patch.subarray(pos, pos + length), outPos);
      pos += length;
      outPos += length;
    } else if (mode === SOURCE_COPY) {
      const [rawDelta, after] = readVarint(patch, pos);
      pos = after;
      sourceOffset += rawDelta & 1 ? -(rawDelta >>> 1) : rawDelta >>> 1;
      if (sourceOffset < 0) throw new Error("SourceCopy vor dem Anfang der Basis-ROM.");
      output.set(base.subarray(sourceOffset, sourceOffset + length), outPos);
      sourceOffset += length;
      outPos += length;
    } else {
      const [rawDelta, after] = readVarint(patch, pos);
      pos = after;
      const delta = rawDelta & 1 ? -(rawDelta >>> 1) : rawDelta >>> 1;
      targetOffset += delta;
      const start = targetOffset;
      if (start < 0 || start >= outPos) throw new Error("TargetCopy vor dem Anfang der Ausgabe.");
      // The copy may read past the bytes written so far: it repeats the region
      // it reads while writing (RLE). Only the target size bounds its end.
      if (start + length > output.length) throw new Error("TargetCopy hinter das Ziel.");
      for (let i = 0; i < length; i++) output[outPos + i] = output[start + i];
      targetOffset += length;
      outPos += length;
    }
  }
  if (outPos !== output.length) throw new Error("Patch endet vor der erwarteten Zielgröße.");
  if (crc32(output) !== header.targetCrc32) {
    throw new Error("Das gepatchte ROM hat nicht die erwartete Prüfsumme.");
  }
  return output;
}

export async function sha1Hex(bytes) {
  if (globalThis.crypto?.subtle) {
    const digest = await crypto.subtle.digest("SHA-1", bytes);
    return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
  }
  // Node fallback keeps the same module usable in tests.
  const { createHash } = await import("node:crypto");
  return createHash("sha1").update(bytes).digest("hex");
}
