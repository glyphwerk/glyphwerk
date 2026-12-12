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

export function readLeb128(data, pos) {
  // Glyphwerk's writer before #89 used LEB128 (bit 7 means *more* bytes follow).
  // Only for reading such old patches; nothing writes this format any more.
  let value = 0;
  let mul = 1;
  for (;;) {
    if (pos >= data.length) throw new Error("truncated BPS varint");
    const byte = data[pos++];
    value += (byte & 0x7f) * mul;
    if (!(byte & 0x80)) return [value, pos];
    mul *= 128;
    if (mul > 2 ** 53) throw new Error("BPS varint is too long");
  }
}

function wellFormed(patch, read) {
  // Parses without any ROM: the actions must end exactly at the checksums and
  // add up to the target size. In the wrong number format that practically never holds.
  try {
    if (patch.length < 16 || MAGIC.some((b, i) => patch[i] !== b)) return false;
    let [, pos] = read(patch, 4);
    const [targetSize, p2] = read(patch, pos);
    const [metadataSize, p3] = read(patch, p2);
    pos = p3 + metadataSize;
    const end = patch.length - 12;
    let total = 0;
    while (pos < end) {
      const [raw, next] = read(patch, pos);
      pos = next;
      const length = Math.floor(raw / 4) + 1;
      const mode = raw % 4;
      if (mode === TARGET_READ) pos += length;
      else if (mode === SOURCE_COPY || mode === TARGET_COPY) pos = read(patch, pos)[1];
      total += length;
      if (total > targetSize) return false;
    }
    return pos === end && total === targetSize;
  } catch {
    return false;
  }
}

/** True for a patch written by Glyphwerk before #89: this patcher applies it, other patchers cannot. */
export function isLegacyBps(patch) {
  return wellFormed(patch, readLeb128) && !wellFormed(patch, readVarint);
}

export function parseBpsHeader(patch, { legacy = false } = {}) {
  if (patch.length < 4 || MAGIC.some((b, i) => patch[i] !== b)) throw new Error("not a BPS patch");
  const read = legacy ? readLeb128 : readVarint;
  let pos = 4;
  const [sourceSize, p1] = read(patch, pos);
  const [targetSize, p2] = read(patch, p1);
  const [metadataSize, p3] = read(patch, p2);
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
 * A patch from Glyphwerk's writer before #89 (LEB128) is applied too; see isLegacyBps.
 * @param {Uint8Array} base
 * @param {Uint8Array} patch
 * @returns {Uint8Array}
 */
export function applyBps(base, patch) {
  try {
    return decode(base, patch, false);
  } catch (err) {
    try {
      return decode(base, patch, true);
    } catch (old) {
      if (isLegacyBps(patch)) throw new Error(`${old.message} (alter Glyphwerk-Patch vor #89)`);
      throw err;
    }
  }
}

function decode(base, patch, legacy) {
  const read = legacy ? readLeb128 : readVarint;
  const header = parseBpsHeader(patch, { legacy });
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
    const [raw, next] = read(patch, pos);
    pos = next;
    // arithmetic, not >>> / &: a length above 2^30 would overflow 32-bit operators
    const length = Math.floor(raw / 4) + 1;
    const mode = raw % 4;
    if (outPos + length > output.length) throw new Error("Patch schreibt über das Ziel hinaus.");
    if (mode === SOURCE_READ) {
      output.set(base.subarray(outPos, outPos + length), outPos);
      outPos += length;
    } else if (mode === TARGET_READ) {
      output.set(patch.subarray(pos, pos + length), outPos);
      pos += length;
      outPos += length;
    } else if (mode === SOURCE_COPY) {
      const [rawDelta, after] = read(patch, pos);
      pos = after;
      sourceOffset += rawDelta & 1 ? -(rawDelta >>> 1) : rawDelta >>> 1;
      if (sourceOffset < 0) throw new Error("SourceCopy vor dem Anfang der Basis-ROM.");
      if (sourceOffset + length > base.length) throw new Error("SourceCopy hinter das Ende der Basis-ROM.");
      output.set(base.subarray(sourceOffset, sourceOffset + length), outPos);
      sourceOffset += length;
      outPos += length;
    } else {
      const [rawDelta, after] = read(patch, pos);
      pos = after;
      const delta = rawDelta & 1 ? -(rawDelta >>> 1) : rawDelta >>> 1;
      // the pre-#89 reader counted from the end of the output, not from a running cursor
      targetOffset = legacy ? outPos + delta : targetOffset + delta;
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
