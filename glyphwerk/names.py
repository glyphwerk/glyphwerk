"""Name and leftover checks for translated catalogs.

``l10n check`` makes sure a translation *uses* the official term when the source has it.
``check_names`` looks the other way round, at what a translation should *not* contain:

* ``source-name``: an official source-language name (``Glare``) stands in the target text
  although the term base gives a different target name. Names that are identical in both
  languages, names that are also a target name of another term, and names the rules list as
  ordinary target-language words (``keep_source_names``) are skipped.
* ``name-typo``: a rare word one edit away from an official target name: one letter added, missing,
  replaced, or two neighbouring letters swapped (``Schlangenbilck``).
  Inflected forms (``inflections``), hyphen/space variants and real words close to a name
  (``word_guard``, title case only; an all-caps word is still reported) are skipped.
* ``source-words``: a run of two or more words that also stand in the entry's source text and
  that includes a word with a curated translation (``suggest``), or a single capitalised word
  with such a translation. Loanwords the team keeps (``keep_words``) never count.
* ``same-as-source``: the translation equals the source after removing control codes, sorted
  into ``sentence`` (4+ words), ``short`` (2-3) and ``word`` (1; often a name on purpose).

All lists are data in a rules file per target language; the code knows no language. The checks
are deterministic and offline. Findings name entry ids and words, never whole texts.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from glyphwerk.glossary import _word, validate_glossary
from glyphwerk.l10n import Finding

_CODES = re.compile(r"\\[A-Za-z.]+|\[[^\]]*\]|\{[^}]*\}")
_WORD = re.compile(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*")
_PART = re.compile(r"[^\W\d_]+")  # hyphenated words split, for the source-word runs (``Hi-Speed``)


@dataclass(frozen=True)
class NameRules:
    keep_source_names: frozenset[str] = frozenset()
    inflections: tuple[str, ...] = ()
    word_guard: frozenset[str] = frozenset()
    suggest: dict[str, str] = field(default_factory=dict)
    keep_words: frozenset[str] = frozenset()
    max_typo_frequency: int = 3

    @classmethod
    def load(cls, path: str | Path | None) -> NameRules:
        if path is None:
            return cls()
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data.get("schema_version") != 1:
            raise ValueError("Unsupported name rules schema_version")
        lists = {}
        for key in ("keep_source_names", "inflections", "word_guard", "keep_words"):
            value = data.get(key, [])
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise ValueError(f"Name rules: {key} must be a list of strings")
            lists[key] = value
        suggest = data.get("suggest", {})
        if not isinstance(suggest, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                    for k, v in suggest.items()):
            raise ValueError("Name rules: suggest must map words to words")
        limit = data.get("max_typo_frequency", 3)
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ValueError("Name rules: max_typo_frequency must be a positive integer")
        fold = lambda values: frozenset(v.casefold() for v in values)  # noqa: E731
        return cls(fold(lists["keep_source_names"]), tuple(lists["inflections"]), fold(lists["word_guard"]),
                   {k.casefold(): v for k, v in suggest.items()}, fold(lists["keep_words"]), limit)


def plain(text: str) -> str:
    """Text without control codes, placeholders and line breaks, NFKC-normalised."""
    return " ".join(_CODES.sub(" ", unicodedata.normalize("NFKC", text)).split())


def words(text: str) -> list[str]:
    return _WORD.findall(plain(text))


def _within_one_edit(a: str, b: str) -> bool:
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    if len(a) == len(b):
        # one substitution, or two neighbouring letters swapped (the most common typing slip)
        return a[i + 1:] == b[i + 1:] or (a[i:i + 2] == b[i:i + 2][::-1] and a[i + 2:] == b[i + 2:])
    return a[i:] == b[i + 1:]


def _deletions(word: str) -> set[str]:
    return {word[:i] + word[i + 1:] for i in range(len(word))} | {word}


def _is_inflection(token: str, name: str, suffixes: tuple[str, ...]) -> bool:
    """The token is the name plus an ending, or the name broken at a line-end hyphen.

    Deliberately one-way: a token *shorter* than the name (``Mega-Armreif`` for ``Mega-Armreife``)
    stays a finding.
    """
    return any(token == name + s for s in suffixes) or (token.endswith("-") and token[:-1] == name)


def _title_case(token: str) -> bool:
    return token[:1].isupper() and token[1:].replace("-", "").islower()


def check_names(catalog: dict, terms: list[dict], rules: NameRules | None = None) -> list[Finding]:
    rules = rules or NameRules()
    terms = validate_glossary({"terms": terms})
    source_names = {t["source"] for t in terms}
    target_names = {t["target"] for t in terms}
    target_fold = {n.casefold() for n in target_names}
    official_fold = target_fold | {n.casefold() for n in source_names}
    by_source: dict[str, set[str]] = defaultdict(set)
    for term in terms:
        by_source[term["source"]].add(term["target"])

    # Source names worth looking for, indexed by their first word for speed.
    wanted: dict[str, list[tuple[str, re.Pattern[str]]]] = defaultdict(list)
    for name, targets in by_source.items():
        folded = name.casefold()
        if folded in {t.casefold() for t in targets} or folded in target_fold or folded in rules.keep_source_names:
            continue
        first = _WORD.findall(name)
        if first:
            wanted[first[0].casefold()].append((name, re.compile(_word(name).pattern, re.IGNORECASE)))
    # Official target names are blanked before the search (``Silph Scope`` must not match inside a
    # target name). Indexed by first word, so each entry only tries the names it can contain.
    mask_index: dict[str, list[tuple[int, re.Pattern[str]]]] = defaultdict(list)
    for name in target_names:
        first = _WORD.findall(name)
        if first:
            mask_index[first[0].casefold()].append((len(name), _word(name)))

    # Single-word official target names for the typo check, by deletion neighbourhood.
    neighbours: dict[str, set[str]] = defaultdict(set)
    for name in target_names:
        if " " not in name and len(name) >= 4:
            for key in _deletions(name.casefold()):
                neighbours[key].add(name)

    entries = [e for e in catalog["entries"] if e.get("target")]
    # Only capitalised (name-like) words count, without case: ``Eher`` and ``EHER`` share one count,
    # the lower-case ``eher`` inside sentences does not make a misspelt name field look common.
    frequency = Counter(w.casefold() for e in entries for w in words(e["target"]) if w[:1].isupper())
    findings: list[Finding] = []
    typo_cache: dict[str, list[str]] = {}

    for entry in entries:
        key, target = entry["id"], entry["target"]
        text = plain(target)
        source_text = plain(entry["source"])

        if text.casefold() == source_text.casefold():
            count = len(words(target))
            kind = "sentence" if count >= 4 else "short" if count >= 2 else "word"
            findings.append(Finding(key, "same-as-source", f"Translation equals the source ({kind}, {count} words)",
                                    "warning"))
            continue

        present = {w.casefold() for w in _WORD.findall(text)}
        masked = text
        for _, pattern in sorted((m for w in present for m in mask_index.get(w, ())),
                                 key=lambda item: item[0], reverse=True):
            masked = pattern.sub(lambda m: " " * len(m.group(0)), masked)
        reported: set[str] = set()
        for token in {w.casefold() for w in _WORD.findall(masked)}:
            for name, pattern in wanted.get(token, ()):
                if name not in reported and pattern.search(masked):
                    reported.add(name)
                    allowed = " or ".join(sorted(by_source[name]))
                    findings.append(Finding(key, "source-name", f"Source name {name!r} in the translation; "
                                                                f"official target name: {allowed}"))

        for token in dict.fromkeys(words(target)):
            if (len(token) < 4 or token.casefold() in official_fold
                    or frequency[token.casefold()] > rules.max_typo_frequency):
                continue
            if not token[0].isupper():
                continue
            if token.casefold() in rules.word_guard and _title_case(token):
                continue
            if token.casefold() in rules.keep_words:
                continue
            if token not in typo_cache:
                folded = token.casefold()
                candidates = set()
                for probe in _deletions(folded):
                    candidates |= neighbours.get(probe, set())
                typo_cache[token] = sorted(
                    n for n in candidates
                    if _within_one_edit(folded, n.casefold())
                    and not _is_inflection(folded, n.casefold(), rules.inflections)
                    and token.replace("-", " ").casefold() != n.casefold())
            if typo_cache[token]:
                findings.append(Finding(key, "name-typo", f"{token!r} is one edit from the official name "
                                                          f"{' / '.join(typo_cache[token])}", "warning"))

        if rules.suggest:
            source_words = {w.casefold() for w in _PART.findall(source_text)}
            run: list[str] = []

            def flush() -> None:
                hinted = [w for w in run if w.casefold() in rules.suggest]
                if len(run) >= 2 and hinted:
                    hints = ", ".join(f"{w} → {rules.suggest[w.casefold()]}" for w in hinted)
                    findings.append(Finding(key, "source-words", f"Source-language words {' '.join(run)!r} "
                                                                 f"({hints})", "warning"))
                elif len(run) == 1 and hinted and run[0][0].isupper():
                    findings.append(Finding(key, "source-words", f"Source-language word {run[0]!r} "
                                                                 f"(→ {rules.suggest[run[0].casefold()]})", "warning"))

            for token in _PART.findall(text):
                folded = token.casefold()
                if folded in source_words and folded not in rules.keep_words and folded not in official_fold:
                    run.append(token)
                else:
                    flush()
                    run = []
            flush()
    return findings
