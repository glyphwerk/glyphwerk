"""Learn how to answer in-game questions (yes/no boxes and option lists).

The policy is deliberately simple and explainable: try every answer of a
question once, keep the one that led to progress, and otherwise prefer the
answer that revealed the most unseen text. Questions are identified by a
technical ID such as a script address, never by game text.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

__all__ = ["AnswerStats", "ChoiceLearner"]


@dataclass
class AnswerStats:
    """What one answer has brought so far."""

    tries: int = 0
    new_texts: int = 0
    progress: int = 0


@dataclass
class ChoiceLearner:
    """Remember the outcome of every answer to every question."""

    questions: dict[str, dict[int, AnswerStats]] = field(default_factory=dict)

    def choose(self, question_id: str, options: int) -> int:
        """Index of the answer to give now (0 = first option, usually "yes")."""
        if options < 1:
            raise ValueError("a question needs at least one option")
        known = {i: s for i, s in self.questions.get(question_id, {}).items() if i < options and s.tries}
        good = [i for i in known if known[i].progress]
        if good:
            return max(good, key=lambda i: (known[i].progress / known[i].tries, -i))
        for i in range(options):
            if i not in known:
                return i
        return max(known, key=lambda i: ((known[i].new_texts + 1) / (known[i].tries + 1), -i))

    def record(self, question_id: str, answer: int, *, new_texts: int = 0, progress: bool = False) -> None:
        """Store what happened after giving ``answer``."""
        if answer < 0 or new_texts < 0:
            raise ValueError("answer and new_texts must be >= 0")
        stats = self.questions.setdefault(question_id, {}).setdefault(answer, AnswerStats())
        stats.tries += 1
        stats.new_texts += new_texts
        stats.progress += int(progress)

    def merge(self, other: ChoiceLearner) -> None:
        """Add the experience of an independent run."""
        for question_id, answers in other.questions.items():
            mine = self.questions.setdefault(question_id, {})
            for i, theirs in answers.items():
                stats = mine.setdefault(i, AnswerStats())
                stats.tries += theirs.tries
                stats.new_texts += theirs.new_texts
                stats.progress += theirs.progress

    def to_json(self) -> dict[str, dict[str, list[int]]]:
        return {
            q: {str(i): [s.tries, s.new_texts, s.progress] for i, s in sorted(a.items())}
            for q, a in sorted(self.questions.items())
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Mapping[str, Iterable[int]]]) -> ChoiceLearner:
        return cls({q: {int(i): AnswerStats(*values) for i, values in a.items()} for q, a in data.items()})
