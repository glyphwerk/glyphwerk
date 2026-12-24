"""Extract pointer-referenced PCS text from a ROM into a private catalog.

The extractor is deliberately conservative: a candidate is accepted only when a
ROM pointer points at it, the byte run is valid Gen-3 PCS (including control-code
argument lengths), it has a terminator, enough letters, and a high share of core
text bytes. Identical decoded strings are deduplicated; the catalog keeps one
entry while the manifest keeps every pointer site for later in-place edits or
relocation.

Game text never belongs in Glyphwerk itself. Write the catalog and manifest into
your own private project repository.
"""
from __future__ import annotations

import hashlib
import re
import struct
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

from glyphwerk.codec.pcs import FC_ARGS, PCS_BYTE_TO_CHAR, decode

ROM_BASE = 0x08000000

POINTER_KINDS = (
    "aligned",
    "xse_loadpointer",
    "xse_bufferstring",
    "xse_msgbox",
    "xse_trainerbattle",
)

# Digits, punctuation, uppercase/lowercase Latin letters and umlauts. Layout and
# directive bytes are not core text; a run dominated by them is usually binary.
CORE_BYTES = frozenset({0x00}) | frozenset(range(0xA1, 0xF7))


@dataclass(frozen=True)
class PointerSite:
    """One place in the ROM that holds ``ROM_BASE + target``."""

    offset: int
    kind: str
    aligned: bool
    target: int | None = None  # set when duplicates are merged: the copy this site really points at

    def as_dict(self) -> dict:
        data = {"offset": self.offset, "kind": self.kind, "aligned": self.aligned}
        if self.target is not None:
            data["target"] = self.target
        return data


@dataclass(frozen=True)
class ExtractedString:
    offset: int
    byte_length: int
    text: str
    sites: tuple[PointerSite, ...]
    budget: int = 0

    @property
    def inplace_budget(self) -> int:
        """Bytes available at the original offset (source length unless slot mode)."""
        return self.budget or self.byte_length


@dataclass
class Extraction:
    catalog: dict
    manifest: dict
    strings: list[ExtractedString]
    pointer_targets: int
    accepted: int
    rejected_boundary: int
    rejected_invalid: int
    duplicates: int
    inner_starts: int = 0
    rejected_too_long: int = 0

    def summary(self) -> dict:
        kinds = Counter(site.kind for string in self.strings for site in string.sites)
        return {
            "ok": True,
            "rom_sha256": self.manifest["rom_sha256"],
            "rom_size": self.manifest["rom_size"],
            "pointer_targets": self.pointer_targets,
            "accepted": self.accepted,
            "rejected_boundary": self.rejected_boundary,
            "rejected_invalid": self.rejected_invalid,
            "rejected_too_long": self.rejected_too_long,
            "entries": len(self.catalog["entries"]),
            "duplicates": self.duplicates,
            "inner_starts": self.inner_starts,
            "pointer_kinds": dict(sorted(kinds.items())),
            "source_bytes": sum(entry["max_bytes"] for entry in self.catalog["entries"]),
        }


def _add_site(
    targets: dict[int, list[PointerSite]],
    *,
    target: int,
    site_offset: int,
    kind: str,
    aligned: bool,
    rom_size: int,
    min_offset: int,
    max_offset: int,
) -> None:
    if not (0 <= target < rom_size) or not (min_offset <= target < max_offset):
        return
    site = PointerSite(offset=site_offset, kind=kind, aligned=aligned)
    targets.setdefault(target, []).append(site)


def discover_pointer_targets(
    rom: bytes | bytearray,
    *,
    min_offset: int = 0,
    max_offset: int | None = None,
    rom_base: int = ROM_BASE,
) -> dict[int, list[PointerSite]]:
    """Return every ROM offset carrying a plausible pointer to a text target."""
    rom = bytes(rom)
    size = len(rom)
    hi = size if max_offset is None else min(size, max_offset)
    targets: dict[int, list[PointerSite]] = {}

    def add(target: int, site_offset: int, kind: str) -> None:
        _add_site(
            targets,
            target=target,
            site_offset=site_offset,
            kind=kind,
            aligned=(site_offset & 3) == 0,
            rom_size=size,
            min_offset=min_offset,
            max_offset=hi,
        )

    # 4-byte aligned ROM words.
    for index, (value,) in enumerate(struct.iter_unpack("<I", rom[: size // 4 * 4])):
        if rom_base <= value < rom_base + size:
            add(value - rom_base, index * 4, "aligned")

    # XSE loadpointer (0F xx) and bufferstring (85 xx), xx <= 03.
    for opcode, kind in ((0x0F, "xse_loadpointer"), (0x85, "xse_bufferstring")):
        for argument in range(4):
            needle = bytes((opcode, argument))
            position = 0
            while True:
                found = rom.find(needle, position)
                if found < 0 or found + 6 > size:
                    break
                (value,) = struct.unpack_from("<I", rom, found + 2)
                if rom_base <= value < rom_base + size:
                    add(value - rom_base, found + 2, kind)
                position = found + 1

    # XSE msgbox (67 <ptr>).
    position = 0
    while True:
        found = rom.find(b"\x67", position)
        if found < 0 or found + 5 > size:
            break
        (value,) = struct.unpack_from("<I", rom, found + 1)
        if rom_base <= value < rom_base + size:
            add(value - rom_base, found + 1, "xse_msgbox")
        position = found + 1

    # XSE trainerbattle variants (5C ... <introPtr> <defeatPtr>).
    position = 0
    while True:
        found = rom.find(b"\x5C", position)
        if found < 0 or found + 5 > size:
            break
        for delta in (6, 10, 14):
            site = found + delta
            if site + 4 > size:
                continue
            (value,) = struct.unpack_from("<I", rom, site)
            if rom_base <= value < rom_base + size:
                add(value - rom_base, site, "xse_trainerbattle")
        position = found + 1

    for target, sites in targets.items():
        unique: dict[tuple[int, str], PointerSite] = {}
        for site in sites:
            unique[(site.offset, site.kind)] = site
        targets[target] = [unique[key] for key in sorted(unique)]
    return targets


def has_clean_start(rom: bytes | bytearray, offset: int) -> bool:
    """True when ``offset`` does not continue an earlier string.

    A clean start follows a terminator directly, or follows zero padding whose
    first non-zero byte is a terminator. A target in the middle of a sentence
    (for example after an inner space) is not a clean start. ``extract_rom``
    keeps such a target only when it is script-referenced, sentence-like and no
    longer accepted string covers it.
    """
    if offset <= 0:
        return True
    previous = rom[offset - 1]
    if previous == 0xFF:
        return True
    if previous != 0x00:
        return False
    position = offset - 2
    while position >= 0 and rom[position] == 0x00:
        position -= 1
    return position >= 0 and rom[position] == 0xFF


def _is_script(rom: bytes | bytearray, offset: int) -> bool:
    """True for a script that starts with ``loadpointer``: its bytes decode as letters, but nobody reads them as text."""
    if rom[offset] != 0x0F or offset + 8 > len(rom) or rom[offset + 1] > 3:
        return False
    return ROM_BASE <= struct.unpack_from("<I", rom, offset + 2)[0] < ROM_BASE + len(rom) and _shows_message(rom, offset + 2)


def _shows_message(rom: bytes | bytearray, site: int) -> bool:
    """True when the pointer at ``site`` belongs to ``loadpointer`` and the next command puts it on screen."""
    if site < 2 or rom[site - 2] != 0x0F or rom[site - 1] > 3 or site + 6 > len(rom):
        return False
    return (rom[site + 4] == 0x09 and rom[site + 5] < 0x0A) or rom[site + 4] in (0x66, 0x67)


def _starts_like_message(rom: bytes | bytearray, offset: int, text: str) -> bool:
    """A new sentence, a speaker or a colour code; the rest of a word is a stale pointer, not a message."""
    inside_word = offset > 0 and 0xBB <= rom[offset - 1] <= 0xEE
    return bool(re.match(r"[A-Z\[.!?¿¡…]|\\q", text)) and not inside_word


def _inside_earlier_string(
    rom: bytes | bytearray,
    offset: int,
    *,
    min_letters: int,
    min_core_share: float,
    max_bytes: int,
) -> bool:
    """True when the strict string after the previous terminator covers ``offset``.

    A suffix may be reachable through its own site (shared suffix) and still be
    the tail of a longer message. The scan backwards makes that visible even
    when the longer string has no pointer of its own.
    """
    start = rom.rfind(b"\xff", max(0, offset - max_bytes), offset)
    if start < 0 or start + 1 >= offset:
        return False
    parsed, _reason = _scan_strict_pcs(
        rom,
        start + 1,
        min_letters=min_letters,
        min_core_share=min_core_share,
        max_bytes=max_bytes,
    )
    if parsed is None:
        return False
    _text, byte_length = parsed
    return start + 1 < offset < start + 1 + byte_length


def _scan_strict_pcs(
    rom: bytes | bytearray,
    offset: int,
    *,
    min_letters: int = 3,
    min_core_share: float = 0.70,
    max_bytes: int = 512,
) -> tuple[tuple[str, int] | None, str | None]:
    """Decode one conservative PCS string and say why a rejection happened.

    The payload is ``(source_notation, byte_length)`` with the ``0xFF``
    terminator included, or ``None`` plus one of ``outside``, ``empty``,
    ``few_letters``, ``core_share``, ``unknown_byte``, ``unknown_subcommand``,
    ``truncated_escape``, ``no_terminator`` and ``too_long``.

    ``too_long`` is the important one: every byte up to the end of the window
    was plausible, so the string probably continues past ``--max-bytes``.
    Callers count it apart from real binary noise, which is how a ROM's
    over-long dialogue stops disappearing silently.
    """
    if max_bytes < 2 or not (0 <= offset < len(rom)):
        return None, "outside"
    end = min(len(rom), offset + max_bytes)
    position = offset
    letters = 0
    core = 0
    text_bytes = 0
    while position < end:
        byte = rom[position]
        if byte == 0xFF:
            if text_bytes == 0:
                return None, "empty"
            if letters < min_letters:
                return None, "few_letters"
            if core / text_bytes < min_core_share:
                return None, "core_share"
            return (decode(rom[offset:position]), position - offset + 1), None
        if byte == 0xFC:
            if position + 1 >= end:
                return None, "truncated_escape"
            subcommand = rom[position + 1]
            if subcommand not in FC_ARGS:
                return None, "unknown_subcommand"
            step = 2 + FC_ARGS[subcommand]
            if position + step > end:
                return None, "truncated_escape"
            position += step
            continue
        if byte == 0x53 and position + 1 < end and rom[position + 1] == 0x54:
            # \pk\mn is one glyph pair (compressed "PKMN"), not two stray bytes.
            core += 2
            text_bytes += 2
            position += 2
            continue
        if byte in (0xF7, 0xF8, 0xF9, 0xFD):
            if position + 2 > end:
                return None, "truncated_escape"
            position += 2
            continue
        character = PCS_BYTE_TO_CHAR.get(byte)
        if character is None and byte not in (0xFA, 0xFB, 0xFE):
            return None, "unknown_byte"
        if character is not None and character.isalpha():
            letters += 1
        if byte in CORE_BYTES:
            core += 1
        text_bytes += 1
        position += 1
    if end >= len(rom):
        return None, "no_terminator"
    return None, "too_long"


def read_strict_pcs(
    rom: bytes | bytearray,
    offset: int,
    *,
    min_letters: int = 3,
    min_core_share: float = 0.70,
    max_bytes: int = 512,
) -> tuple[str, int] | None:
    """Decode one conservative PCS string; return ``(source_notation, byte_length)``.

    ``byte_length`` includes the 0xFF terminator. Unknown bytes, unknown FC
    subcommands, missing terminators and implausible byte runs return ``None``.
    """
    payload, _reason = _scan_strict_pcs(
        rom,
        offset,
        min_letters=min_letters,
        min_core_share=min_core_share,
        max_bytes=max_bytes,
    )
    return payload


def _next_pcs_start(rom: bytes | bytearray, start: int, *, cap: int) -> int | None:
    """Return the first valid PCS string after a zero run beginning at ``start``."""
    limit = min(len(rom), start + cap)
    position = start
    while position < limit and rom[position] == 0x00:
        position += 1
    if position == start or position >= len(rom):
        return None
    if read_strict_pcs(rom, position, min_letters=1, min_core_share=0.0, max_bytes=cap) is None:
        return None
    return position


def slot_budgets(
    rom: bytes | bytearray,
    strings: list[ExtractedString],
    *,
    cap: int = 255,
) -> list[ExtractedString]:
    """Extend each budget over zero padding up to the next valid string.

    Text tables pad short entries with ``0x00``. That padding is free space for
    a longer translation as long as the next string stays intact. Only a pure
    zero run that ends exactly at a valid PCS string qualifies, so table entries
    that are not pointer targets still bound the slot. Any other gap keeps the
    source length, so the default remains conservative.
    """
    out = []
    for string in strings:
        budget = string.byte_length
        end = string.offset + string.byte_length
        next_start = _next_pcs_start(rom, end, cap=cap)
        if next_start is not None and next_start > end:
            budget = min(next_start - string.offset, max(string.byte_length, cap))
        out.append(ExtractedString(
            offset=string.offset,
            byte_length=string.byte_length,
            text=string.text,
            sites=string.sites,
            budget=budget,
        ))
    return out


def _merge_duplicates(strings: list[ExtractedString]) -> list[ExtractedString]:
    grouped: dict[str, list[ExtractedString]] = {}
    for string in strings:
        grouped.setdefault(string.text, []).append(string)
    merged = []
    for text, group in grouped.items():
        # A merged entry keeps the lowest offset; each site remembers the copy it points at.
        sites = tuple(sorted({replace(site, target=string.offset) if len(group) > 1 else site
                              for string in group for site in string.sites},
                             key=lambda site: (site.offset, site.kind)))
        merged.append(ExtractedString(
            offset=min(string.offset for string in group),
            byte_length=max(string.byte_length for string in group),
            text=text,
            sites=sites,
            budget=max(string.inplace_budget for string in group),
        ))
    return sorted(merged, key=lambda string: string.offset)


def extract_rom(
    rom: bytes | bytearray,
    *,
    language: str = "de",
    source_language: str = "en",
    dedupe: bool = True,
    min_letters: int = 3,
    min_core_share: float = 0.70,
    max_bytes: int = 512,
    min_offset: int = 0,
    max_offset: int | None = None,
    pointer_kinds: tuple[str, ...] | None = None,
    allow_inner: bool = False,
    budget: str = "source",
    slot_cap: int = 255,
) -> Extraction:
    """Extract strings and build a schema-v1 catalog plus a pointer-site manifest."""
    if not rom:
        raise ValueError("ROM is empty")
    if min_letters < 0:
        raise ValueError("min_letters must be >= 0")
    if not 0.0 <= min_core_share <= 1.0:
        raise ValueError("min_core_share must be between 0 and 1")
    if max_bytes < 2:
        raise ValueError("max_bytes must be at least 2")
    size = len(rom)
    hi = size if max_offset is None else min(size, max_offset)
    if not 0 <= min_offset < hi:
        raise ValueError("min_offset must be below max_offset")

    selected = set(POINTER_KINDS if pointer_kinds is None else pointer_kinds)
    unknown = selected - set(POINTER_KINDS)
    if unknown:
        raise ValueError(f"Unknown pointer kinds: {', '.join(sorted(unknown))}")
    if not selected:
        raise ValueError("At least one pointer kind is required")
    if budget not in {"source", "slot"}:
        raise ValueError("budget must be 'source' or 'slot'")
    if slot_cap < 2:
        raise ValueError("slot_cap must be at least 2")

    targets = discover_pointer_targets(rom, min_offset=min_offset, max_offset=hi)
    parsed_targets: list[tuple[int, str, int, tuple[PointerSite, ...], bool]] = []
    rejected_invalid = 0
    rejected_too_long = 0
    for target in sorted(targets):
        sites = targets[target]
        if not any(site.kind in selected for site in sites) or _is_script(rom, target):
            continue
        parsed, reason = _scan_strict_pcs(
            rom,
            target,
            min_letters=min_letters,
            min_core_share=min_core_share,
            max_bytes=max_bytes,
        )
        if parsed is None:
            rejected_invalid += 1
            if reason == "too_long":
                rejected_too_long += 1
            continue
        text, byte_length = parsed
        parsed_targets.append((target, text, byte_length, tuple(sites), has_clean_start(rom, target)))

    # A message command that points into a longer string shows the rest as a message of its own.
    shown = {
        target: any(_shows_message(rom, site.offset) for site in sites)
        for target, _text, _length, sites, _clean in parsed_targets
    }
    inner_messages = {
        target for target, text, _length, _sites, clean in parsed_targets
        if not clean and shown[target] and _starts_like_message(rom, target, text)
    }

    accepted: list[ExtractedString] = []
    rejected_boundary = 0
    inner_starts = 0
    covered: list[tuple[int, int]] = []
    for target, text, byte_length, sites, clean in parsed_targets:
        if not shown[target] and any(
            inner in inner_messages and not re.search(rb"[\xbb-\xee]{3}", rom[target:inner])
            for inner in range(target + 1, min(target + 33, target + byte_length))
        ):
            rejected_boundary += 1  # script bytes in front of a message, decoded as a few odd letters
            continue
        if not clean and not allow_inner and target not in inner_messages:
            # Hacks keep field prompts right behind the operand of the script
            # command that shows them (0x02 is both an operand and "Á"), so the
            # preceding byte alone cannot tell a message from a fragment. Take
            # only script-referenced, sentence-like text that no longer accepted
            # string covers.
            xse_site = any(site.kind.startswith("xse_") for site in sites)
            sentence_like = "A" <= text[:1] <= "Z" and " " in text
            tail = _inside_earlier_string(
                rom,
                target,
                min_letters=min_letters,
                min_core_share=min_core_share,
                max_bytes=max_bytes,
            )
            if not (xse_site and sentence_like) or tail or any(
                start < target < end for start, end in covered
            ):
                rejected_boundary += 1
                continue
        if not clean:
            inner_starts += 1
        accepted.append(ExtractedString(offset=target, byte_length=byte_length, text=text, sites=sites))
        covered.append((target, target + byte_length))

    if budget == "slot" and accepted:
        accepted = slot_budgets(rom, accepted, cap=slot_cap)
    strings = _merge_duplicates(accepted) if dedupe else accepted
    duplicates = len(accepted) - len(strings)

    entries = []
    for string in strings:
        kinds = sorted({site.kind for site in string.sites})
        entries.append({
            "id": f"str.{string.offset:x}",
            "source": string.text,
            "target": "",
            "category": "rom_text",
            "context": f"ROM text; {len(string.sites)} pointer site(s): {', '.join(kinds)}",
            "max_bytes": string.inplace_budget,
            "pointer_sites": len(string.sites),
        })

    manifest_entries = [
        {
            "id": entry["id"],
            "offset": string.offset,
            "byte_length": string.byte_length,
            "inplace_budget": string.inplace_budget,
            "sites": [site.as_dict() for site in string.sites],
        }
        for entry, string in zip(entries, strings, strict=True)
    ]

    digest = hashlib.sha256(bytes(rom)).hexdigest()
    catalog = {
        "schema_version": 1,
        "source_language": source_language,
        "language": language,
        "entries": entries,
    }
    manifest = {
        "schema_version": 1,
        "tool": "glyphwerk extract",
        "rom_sha256": digest,
        "rom_size": size,
        "pointer_targets": len(targets),
        "entries": manifest_entries,
    }
    return Extraction(
        catalog=catalog,
        manifest=manifest,
        strings=strings,
        pointer_targets=len(targets),
        accepted=len(accepted),
        rejected_boundary=rejected_boundary,
        rejected_invalid=rejected_invalid,
        rejected_too_long=rejected_too_long,
        duplicates=duplicates,
        inner_starts=inner_starts,
    )


def extract_file(rom_path: str | Path, **kwargs) -> Extraction:
    """Read ``rom_path`` and extract it; the caller owns catalog/manifest output."""
    return extract_rom(Path(rom_path).read_bytes(), **kwargs)
