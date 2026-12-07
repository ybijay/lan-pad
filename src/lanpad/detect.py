"""Guess whether a piece of text is Markdown.

The browser runs the same heuristic (static/app.js) so the composer can show
its guess before sending. Keep the two in sync.
"""

from __future__ import annotations

import re

# Each pattern is one "signal". Strong signals count double.
_SIGNALS: list[tuple[re.Pattern[str], int]] = [
    (re.compile(r"^#{1,6}\s+\S", re.M), 1),  # heading
    (re.compile(r"^\s*[-*+]\s+\S", re.M), 1),  # bullet list
    (re.compile(r"^\s*\d+[.)]\s+\S", re.M), 1),  # numbered list
    (re.compile(r"^>\s?\S", re.M), 1),  # quote
    (re.compile(r"\[[^\]\n]+\]\([^)\s]+\)"), 1),  # [link](url)
    (re.compile(r"(\*\*|__)[^\s*_][^\n]*?\1"), 1),  # **bold**
    (re.compile(r"`[^`\n]+`"), 1),  # `inline code`
    (re.compile(r"^- \[[ xX]\] ", re.M), 1),  # task list
    (re.compile(r"^(```|~~~)", re.M), 2),  # fenced code block
    (re.compile(r"^\s*\|.+\|\s*\n\s*\|[\s:|-]+\|\s*$", re.M), 2),  # table
]


def looks_like_markdown(text: str) -> bool:
    score = sum(weight for pattern, weight in _SIGNALS if pattern.search(text))
    return score >= 2
