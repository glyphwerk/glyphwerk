"""Language profiles: target alphabets, coverage checks and one-byte remap planning.

A language profile is a public planning document under ``profiles/languages/``.
It never contains game text or ROM offsets. ``status`` is either ``supported``
(the codec covers the whole alphabet today) or ``planning`` (font, encoding or
engine work is still required).

The Western profiles describe what the Gen-3 PCS codec already provides. The
Russian profile stays ``planning``: :func:`plan_single_byte_remap` only shows a
candidate slot assignment. A real font must draw those slots and the target
engine must prove they are unused at runtime before anyone calls it supported.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from glyphwerk.codec.pcs import CHAR_TO_PCS, FC_ARGS, PCS_BYTE_TO_CHAR, encode

_TAG = re.compile(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*")
_NORMALIZATIONS = {"NFC", "NFD", "NFKC", "NFKD"}
_STATUSES = {"supported", "planning"}
_CONTROL_BYTES = frozenset({0xF7, 0xF8, 0xF9, 0xFA, 0xFB, 0xFC, 0xFD, 0xFE, 0xFF})
# 0x53/0x54 form the \pk\mn ligature and are not free text bytes even though the
# Western map does not list them as standalone characters.
_LIGATURE_BYTES = frozenset({0x53, 0x54})


@dataclass(frozen=True)
class LanguageProfile:
    language_tag: str
    status: str
    unicode_normalization: str | None = None
    alphabet: str = ""
    repertoire: str = ""
    baseline_source_characters: str = ""
    common_words: tuple[str, ...] = ()
    character_table: str | None = None
    encoding: dict[str, Any] = field(default_factory=dict)
    font: dict[str, Any] = field(default_factory=dict)
    first_probe: tuple[str, ...] = ()
    unsupported_policy: str = "reject"
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def usable(self) -> bool:
        return self.status == "supported"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> LanguageProfile:
        if data.get("schema_version") != 1:
            raise ValueError(f"Unsupported language profile schema_version: {data.get('schema_version')!r}")
        tag = data.get("language_tag")
        if not isinstance(tag, str) or not _TAG.fullmatch(tag):
            raise ValueError(f"Invalid language_tag: {tag!r}")
        status = data.get("status")
        if status not in _STATUSES:
            raise ValueError(f"Unknown language profile status: {status!r}")
        normalization = data.get("unicode_normalization")
        if normalization is not None and normalization not in _NORMALIZATIONS:
            raise ValueError(f"Unknown unicode_normalization: {normalization!r}")
        policy = data.get("unsupported_policy", "reject")
        if policy != "reject":
            raise ValueError(f"Unknown unsupported_policy: {policy!r}")
        alphabet = data.get("alphabet", "")
        repertoire = data.get("repertoire", "")
        baseline = data.get("baseline_source_characters", "")
        for name, value in (("alphabet", alphabet), ("repertoire", repertoire),
                            ("baseline_source_characters", baseline)):
            if not isinstance(value, str):
                raise ValueError(f"{name} must be a string")
        probes = data.get("first_probe", [])
        if not isinstance(probes, list) or any(not isinstance(text, str) or not text for text in probes):
            raise ValueError("first_probe must be a list of non-empty strings")
        raw_common = data.get("common_words", [])
        if not isinstance(raw_common, list) or any(
            not isinstance(word, str) or not word.strip() for word in raw_common
        ):
            raise ValueError("common_words must be a list of non-empty strings")
        common_words = tuple(dict.fromkeys(word.strip().casefold() for word in raw_common))
        encoding = data.get("encoding", {})
        font = data.get("font", {})
        if not isinstance(encoding, dict) or not isinstance(font, dict):
            raise ValueError("encoding and font must be objects")
        table = data.get("character_table")
        if status == "supported":
            if not alphabet:
                raise ValueError("A supported profile needs a non-empty alphabet")
            if not table:
                raise ValueError("A supported profile needs a character_table")
            if int(encoding.get("bytes_per_glyph", 1)) != 1:
                raise ValueError("Only one-byte language profiles can be supported today")
            missing = sorted({char for char in alphabet if char not in CHAR_TO_PCS})
            if missing:
                raise ValueError(f"Alphabet has characters outside the codec: {''.join(missing)!r}")
        return cls(
            language_tag=tag,
            status=status,
            unicode_normalization=normalization,
            alphabet=alphabet,
            repertoire=repertoire,
            baseline_source_characters=baseline,
            common_words=common_words,
            character_table=table,
            encoding=dict(encoding),
            font=dict(font),
            first_probe=tuple(probes),
            unsupported_policy=policy,
            raw=dict(data),
        )

    @property
    def allowed_characters(self) -> set[str]:
        return set(self.alphabet) | set(self.repertoire) | set(self.baseline_source_characters)

    @property
    def letters(self) -> frozenset[str]:
        """Alphabetic characters defined by this profile's alphabet."""
        return frozenset(char for char in self.alphabet if char.isalpha())

    def foreign_letters(self, text: str) -> frozenset[str]:
        """Return alphabetic characters in ``text`` outside this profile's alphabet."""
        known = self.letters
        if not known:
            return frozenset()
        return frozenset(char for char in text if char.isalpha() and char not in known)


def source_text_reasons(
    text: str,
    profile: LanguageProfile,
    *,
    source_profile: LanguageProfile | None = None,
) -> tuple[str, ...]:
    """Heuristic reasons why ``text`` may contain leftover source-language text.

    Uses only the target and optional source ``LanguageProfile`` definitions
    (alphabet letters and optional ``common_words``) without hardcoded
    character sets or word lists.
    """
    reasons: list[str] = []
    outside = profile.foreign_letters(text)
    if source_profile is not None and source_profile.letters:
        source_only = sorted(outside & source_profile.letters)
        if source_only:
            reasons.append("foreign_letters:" + "".join(source_only))
    elif outside:
        reasons.append("foreign_letters:" + "".join(sorted(outside)))

    if source_profile is not None and source_profile.common_words:
        token_letters = source_profile.letters or profile.letters
        if token_letters:
            char_class = "".join(re.escape(ch) for ch in sorted(token_letters))
            tokens = {match.group(0).casefold() for match in re.finditer(rf"[{char_class}]+", text)}
            source_markers = set(source_profile.common_words) - set(profile.common_words)
            hits = sorted(tokens & source_markers)
            if hits:
                reasons.append("source_words:" + ",".join(hits))
    return tuple(reasons)


def looks_like_source_text(
    text: str,
    profile: LanguageProfile,
    *,
    source_profile: LanguageProfile | None = None,
) -> bool:
    """True when the profile-based heuristic flags ``text`` as likely source text."""
    return bool(source_text_reasons(text, profile, source_profile=source_profile))


def load_language_profile(path: str | Path) -> LanguageProfile:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    return LanguageProfile.from_dict(raw)


@dataclass(frozen=True)
class LanguageCheck:
    language_tag: str
    status: str
    normalized: bool
    missing: tuple[str, ...]
    unencodable: tuple[str, ...]
    literal_characters: int

    @property
    def ok(self) -> bool:
        return self.normalized and not self.missing and not self.unencodable

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "language_tag": self.language_tag,
            "status": self.status,
            "usable": self.status == "supported",
            "normalized": self.normalized,
            "missing": list(self.missing),
            "unencodable": list(self.unencodable),
            "literal_characters": self.literal_characters,
        }


def _literal_characters(raw: bytes) -> list[str]:
    """Return the glyph characters a PCS byte string actually prints.

    Control codes, buffers and colour commands are skipped, so source notation
    such as ``{PLAYER}`` or ``[#FD01]`` never counts as missing alphabet letters.
    """
    out: list[str] = []
    i = 0
    while i < len(raw):
        byte = raw[i]
        if byte == 0xFF:
            break
        if byte in (0xFA, 0xFB, 0xFE):
            i += 1
            continue
        if byte == 0xFC:
            sub = raw[i + 1] if i + 1 < len(raw) else 0
            i += 2 + FC_ARGS.get(sub, 1)
            continue
        if byte in (0xF7, 0xF8, 0xF9):
            i += 2
            continue
        if byte == 0xFD:
            i += 2
            continue
        char = PCS_BYTE_TO_CHAR.get(byte)
        if char is not None:
            out.append(char)
        i += 1
    return out


def check_text(text: str, profile: LanguageProfile) -> LanguageCheck:
    """Check one string against a language profile without trusting source notation."""
    normalized = unicodedata.normalize(profile.unicode_normalization or "NFC", text)
    raw, unencodable = encode(text)
    literal = _literal_characters(raw)
    missing = sorted(
        {char for char in literal if char not in profile.allowed_characters}
        | {char for char in unencodable if char not in profile.allowed_characters}
    )
    return LanguageCheck(
        language_tag=profile.language_tag,
        status=profile.status,
        normalized=normalized == text,
        missing=tuple(missing),
        unencodable=tuple(sorted(set(unencodable))),
        literal_characters=len(literal),
    )


def check_catalog(catalog: dict[str, Any], profile: LanguageProfile) -> dict[str, Any]:
    """Check every translated target in a catalog and report per-entry findings."""
    findings = []
    checked = 0
    for entry in catalog.get("entries", []):
        target = entry.get("target", "")
        if not target:
            continue
        checked += 1
        result = check_text(target, profile)
        if not result.ok:
            findings.append({"id": entry.get("id", ""), **result.as_dict()})
    return {"ok": not findings, "checked": checked, "findings": findings}


@dataclass(frozen=True)
class RemapPlan:
    language_tag: str
    bytes_per_glyph: int
    applicable: bool
    fits: bool
    required: int
    needing_slot: int
    free_slots: int
    mapping: dict[str, int]
    unmapped: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.fits if self.applicable else True,
            "language_tag": self.language_tag,
            "bytes_per_glyph": self.bytes_per_glyph,
            "applicable": self.applicable,
            "fits": self.fits,
            "required": self.required,
            "needing_slot": self.needing_slot,
            "free_slots": self.free_slots,
            "mapping": {char: f"0x{byte:02X}" for char, byte in self.mapping.items()},
            "unmapped": list(self.unmapped),
            "caveat": "Candidate only: the font must draw these bytes and the engine must prove they are unused.",
        }


def free_text_slots(*, reserved_bytes: tuple[int, ...] = ()) -> list[int]:
    """Return PCS bytes that carry no Western glyph and are safe to consider for a remap."""
    blocked = set(_CONTROL_BYTES) | set(_LIGATURE_BYTES) | set(reserved_bytes)
    return [byte for byte in range(0x20, 0x100) if byte not in PCS_BYTE_TO_CHAR and byte not in blocked]


def plan_single_byte_remap(
    profile: LanguageProfile,
    *,
    reserved_bytes: tuple[int, ...] = (),
) -> RemapPlan:
    """Plan a one-byte alphabet remap from free PCS slots; never claims in-game support."""
    bytes_per_glyph = int(profile.encoding.get("bytes_per_glyph", 1))
    if bytes_per_glyph != 1:
        return RemapPlan(profile.language_tag, bytes_per_glyph, False, False, 0, 0, 0, {}, ())
    required: list[str] = []
    for char in profile.alphabet + profile.baseline_source_characters:
        if char not in required:
            required.append(char)
    new_chars = [char for char in required if char not in CHAR_TO_PCS]
    slots = free_text_slots(reserved_bytes=reserved_bytes)
    mapping = {char: CHAR_TO_PCS[char] for char in required if char in CHAR_TO_PCS}
    for char, byte in zip(new_chars, slots, strict=False):
        mapping[char] = byte
    unmapped = tuple(new_chars[len(slots):])
    return RemapPlan(
        language_tag=profile.language_tag,
        bytes_per_glyph=bytes_per_glyph,
        applicable=True,
        fits=not unmapped,
        required=len(required),
        needing_slot=len(new_chars),
        free_slots=len(slots),
        mapping=mapping,
        unmapped=unmapped,
    )
