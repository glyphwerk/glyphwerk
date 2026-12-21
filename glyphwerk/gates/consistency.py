"""Warn-only gate: detect mixed spellings (hyphen, space, joined) across live texts."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from glyphwerk.extract import extract_rom
from glyphwerk.language import LanguageProfile, source_text_reasons

# Line and scroll breaks behave like spaces between wrapped words.
_SOFT_BREAK_RE = re.compile(r"\\[nl]")
# Buffers, raw byte escapes, page breaks, ligature and quote escapes act as hard boundaries
# so unrelated words across a placeholder are never joined into a candidate phrase.
_HARD_BOUNDARY_RE = re.compile(
    r"\[#[0-9A-Fa-f]+\]"
    r"|\[(?:player|rival|buffer\d+)\]"
    r"|\{(?:PLAYER|RIVAL|BUFFER\d+|COLOR [A-Z]+)\}"
    r"|\\pk\\mn"
    r"|\\(?:p|\.|qo|qc)"
)


@dataclass(frozen=True)
class ConsistencyVariant:
    form: str
    kind: str
    count: int
    display: str
    examples: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConsistencyFinding:
    key: str
    total_count: int
    variants: tuple[ConsistencyVariant, ...]
    likely_source: bool = False
    source_reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class ConsistencyReport:
    language_tag: str
    source_language_tag: str | None
    texts_scanned: int
    findings: tuple[ConsistencyFinding, ...]

    @property
    def ok(self) -> bool:
        """Warn-only gate: candidate findings are never errors."""
        return True

    def as_dict(self) -> dict[str, Any]:
        return {
            "gate": "consistency",
            "warn_only": True,
            "ok": True,
            "language_tag": self.language_tag,
            "source_language_tag": self.source_language_tag,
            "texts_scanned": self.texts_scanned,
            "finding_count": len(self.findings),
            "findings": [
                {
                    "key": finding.key,
                    "total_count": finding.total_count,
                    "likely_source": finding.likely_source,
                    "source_reasons": list(finding.source_reasons),
                    "variants": [
                        {
                            "form": variant.form,
                            "kind": variant.kind,
                            "display": variant.display,
                            "count": variant.count,
                            "examples": list(variant.examples),
                            "sources": list(variant.sources),
                        }
                        for variant in finding.variants
                    ],
                }
                for finding in self.findings
            ],
        }


@dataclass
class _VariantBucket:
    count: int = 0
    surfaces: Counter[str] | None = None
    examples: list[str] | None = None
    sources: list[str] | None = None

    def record(self, surface: str, example: str, source: str, max_examples: int) -> None:
        self.count += 1
        if self.surfaces is None:
            self.surfaces = Counter()
        self.surfaces[surface] += 1
        if self.examples is None:
            self.examples = []
        if example and example not in self.examples and len(self.examples) < max_examples:
            self.examples.append(example)
        if self.sources is None:
            self.sources = []
        if source and source not in self.sources and len(self.sources) < max_examples:
            self.sources.append(source)


def _variant_kind(form: str) -> str:
    has_hyphen = "-" in form
    has_space = " " in form
    if has_hyphen and has_space:
        return "mixed"
    if has_hyphen:
        return "hyphen"
    if has_space:
        return "space"
    return "joined"


def _normalize_text(text: str, profile: LanguageProfile) -> str:
    normalized = text
    if profile.unicode_normalization:
        normalized = unicodedata.normalize(profile.unicode_normalization, normalized)
    normalized = _HARD_BOUNDARY_RE.sub("|", normalized)
    normalized = _SOFT_BREAK_RE.sub(" ", normalized)
    return normalized


def _extract_phrases(
    text: str,
    word_re: re.Pattern[str],
    phrase_re: re.Pattern[str],
) -> list[list[str]]:
    """Split text into contiguous phrases of word/hyphen items separated only by spaces."""
    phrases: list[list[str]] = []
    for match in phrase_re.finditer(text):
        words = word_re.findall(match.group(0))
        if words:
            phrases.append(words)
    return phrases


def _collapse_key(surface: str) -> str:
    return surface.replace("-", "").replace(" ", "").casefold()


def _canonical_form(surface: str) -> str:
    return re.sub(r" +", " ", surface.strip()).casefold()


def _make_example(words: list[str], start: int, end: int) -> str:
    lo = max(0, start - 3)
    hi = min(len(words), end + 3)
    return " ".join(words[lo:hi])


def check_consistency(
    texts: Iterable[str | tuple[str, str]],
    profile: LanguageProfile,
    *,
    source_profile: LanguageProfile | None = None,
    min_length: int = 2,
    max_examples: int = 5,
    max_parts: int = 6,
) -> ConsistencyReport:
    """Find mixed spellings differing only by hyphen, space, or joining.

    ``texts`` may yield plain strings or ``(source_id, text)`` pairs. Letter
    classes and leftover source-language heuristics come strictly from
    ``profile`` (and optional ``source_profile``).
    """
    if min_length < 2:
        raise ValueError("min_length must be at least 2")
    if max_examples < 0:
        raise ValueError("max_examples must be >= 0")
    if max_parts < 2:
        raise ValueError("max_parts must be at least 2")

    letters = set(profile.letters)
    if not letters:
        raise ValueError(
            f"Language profile {profile.language_tag!r} has no alphabet letters for consistency scanning"
        )
    if source_profile is not None:
        letters |= source_profile.letters

    char_class = "".join(re.escape(ch) for ch in sorted(letters))
    word_pat = rf"[{char_class}]+(?:-[{char_class}]+)*"
    word_re = re.compile(word_pat)
    # Require spaces (not punctuation or hard boundaries) between words in one phrase.
    phrase_re = re.compile(rf"{word_pat}(?:[ \t]+{word_pat})*")

    parsed_texts: list[tuple[str, list[list[str]]]] = []
    forms_by_key: dict[str, dict[str, _VariantBucket]] = {}
    max_hyphen_parts = 2

    # Pass 1: collect all single words and hyphenated compounds.
    for index, item in enumerate(texts):
        if isinstance(item, tuple):
            source_id, raw_text = item
        else:
            source_id, raw_text = f"text.{index}", item
        cleaned = _normalize_text(raw_text, profile)
        phrases = _extract_phrases(cleaned, word_re, phrase_re)
        parsed_texts.append((source_id, phrases))
        for words in phrases:
            for pos, word in enumerate(words):
                if "-" in word:
                    max_hyphen_parts = max(max_hyphen_parts, word.count("-") + 1)
                key = _collapse_key(word)
                if len(key) < min_length:
                    continue
                form = _canonical_form(word)
                bucket = forms_by_key.setdefault(key, {}).setdefault(form, _VariantBucket())
                bucket.record(word, _make_example(words, pos, pos + 1), source_id, max_examples)

    # Pass 2: collect adjacent space-separated spans matching a Pass-1 key.
    max_span = min(max(3, max_hyphen_parts), max_parts)
    for source_id, phrases in parsed_texts:
        for words in phrases:
            total = len(words)
            for start in range(total):
                end_limit = min(total, start + max_span)
                joined_parts = words[start]
                for end in range(start + 2, end_limit + 1):
                    joined_parts += " " + words[end - 1]
                    key = _collapse_key(joined_parts)
                    if key not in forms_by_key:
                        continue
                    form = _canonical_form(joined_parts)
                    bucket = forms_by_key[key].setdefault(form, _VariantBucket())
                    bucket.record(joined_parts, _make_example(words, start, end), source_id, max_examples)

    findings: list[ConsistencyFinding] = []
    for key, buckets in forms_by_key.items():
        if len(buckets) < 2:
            continue
        variants = tuple(
            ConsistencyVariant(
                form=form,
                kind=_variant_kind(form),
                count=bucket.count,
                display=bucket.surfaces.most_common(1)[0][0] if bucket.surfaces else form,
                examples=tuple(bucket.examples or ()),
                sources=tuple(bucket.sources or ()),
            )
            for form, bucket in sorted(buckets.items(), key=lambda kv: (-kv[1].count, kv[0]))
        )
        reasons_set: set[str] = set()
        for variant in variants:
            reasons_set.update(
                source_text_reasons(variant.display, profile, source_profile=source_profile)
            )
        reasons = tuple(sorted(reasons_set))
        findings.append(
            ConsistencyFinding(
                key=key,
                total_count=sum(variant.count for variant in variants),
                variants=variants,
                likely_source=bool(reasons),
                source_reasons=reasons,
            )
        )

    findings.sort(key=lambda item: (-item.total_count, item.key))
    return ConsistencyReport(
        language_tag=profile.language_tag,
        source_language_tag=source_profile.language_tag if source_profile is not None else None,
        texts_scanned=len(parsed_texts),
        findings=tuple(findings),
    )


def check_rom_consistency(
    rom: bytes | bytearray,
    profile: LanguageProfile,
    *,
    source_profile: LanguageProfile | None = None,
    min_length: int = 2,
    max_examples: int = 5,
    max_parts: int = 6,
    min_letters: int = 2,
    min_core_share: float = 0.70,
    max_bytes: int = 512,
    min_offset: int = 0,
    max_offset: int | None = None,
    pointer_kinds: tuple[str, ...] | None = None,
    allow_inner: bool = False,
) -> ConsistencyReport:
    """Collect all live pointer-referenced PCS texts from ``rom`` and check spelling consistency."""
    extraction = extract_rom(
        rom,
        language=profile.language_tag,
        source_language=source_profile.language_tag if source_profile is not None else "en",
        dedupe=False,
        min_letters=min_letters,
        min_core_share=min_core_share,
        max_bytes=max_bytes,
        min_offset=min_offset,
        max_offset=max_offset,
        pointer_kinds=pointer_kinds,
        allow_inner=allow_inner,
    )
    items = [(f"0x{entry.offset:X}", entry.text) for entry in extraction.strings]
    return check_consistency(
        items,
        profile,
        source_profile=source_profile,
        min_length=min_length,
        max_examples=max_examples,
        max_parts=max_parts,
    )


def format_report(report: ConsistencyReport) -> str:
    """Render a compact human-readable summary for the warn-only consistency gate."""
    lines: list[str] = []
    for finding in report.findings:
        parts = ", ".join(
            f"{variant.display!r} ({variant.kind}, {variant.count}x)"
            for variant in finding.variants
        )
        tag = f" [possible source: {', '.join(finding.source_reasons)}]" if finding.likely_source else ""
        lines.append(f"WARN {finding.key}: {parts}{tag}")
        for variant in finding.variants:
            if variant.examples:
                source_label = f" [{', '.join(variant.sources)}]" if variant.sources else ""
                lines.append(f"  - {variant.display}: {variant.examples[0]}{source_label}")
    status = "WARN" if report.findings else "GREEN"
    lines.append(
        f"[gate:consistency] texts={report.texts_scanned} findings={len(report.findings)} (warn-only) -> {status}"
    )
    return "\n".join(lines)
