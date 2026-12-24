"""Rules that keep automatic memory honest and safe.

These checks don't depend on the language model following instructions:
testing showed a 3B model will sometimes store a password it was told not to,
or "infer" facts the user never said.
"""

from __future__ import annotations

import re

SECRET_PATTERNS = [
    re.compile(p, re.I) for p in (
        r"\bpass(word|code|phrase)s?\b", r"\bpin\b(?:\s*(?:code|number))?", r"\bcvv\b|\bcvc\b",
        r"\bsecurity (code|question|answer)", r"\b(api|secret|access|private)[ _-]?keys?\b",
        r"\btoken\b", r"\bseed phrase\b|\brecovery (phrase|code)s?\b", r"\b2fa\b|\botp\b",
        r"\b(?:\d[ -]?){12,19}\b",  # card / account numbers
        r"\b(iban|routing number|sort code|account number|card number|ssn|social security number)\b",
        r"\btax file number\b|\bird number\b|\bpassport number\b",
    )
]

SENSITIVE_TOPICS = {"health", "finance"}
SENSITIVE_WORDS = re.compile(
    r"\b(diagnos\w*|illness|disease|diabet\w*|cancer|depress\w*|anxiety|medication|therapy|pregnan\w*|"
    r"salary|income|debt|loan|bank|mortgage|lawsuit|criminal|religio\w*|sexual\w*|immigration|visa status)\b", re.I)

STOPWORDS = set("""
the user user's users a an and or of to in on at for with by from is are was were be been being has have had
their they them his her he she it its this that these those as about into over under than then so such
very really just also not no yes will would can could should may might must do does did done get got
being i me my mine we our us you your yours who whom which what when where why how there here all any
some more most other own same up down out off again further once both each few only too s t now one
""".split())

FIRST_PERSON = re.compile(
    r"\b(i|i'm|im|i've|i'd|i'll|me|my|mine|myself|we|we're|we've|our|ours|us|remember|call me)\b", re.I)


def contains_secret(text: str) -> bool:
    return any(p.search(text) for p in SECRET_PATTERNS)


def looks_sensitive(text: str, topic: str | None) -> bool:
    return (topic in SENSITIVE_TOPICS) or bool(SENSITIVE_WORDS.search(text))


def worth_scanning(user_text: str) -> bool:
    """Cheap pre-filter: only messages that talk about the user go to the model."""
    return len(user_text.strip()) >= 8 and bool(FIRST_PERSON.search(user_text))


def _stems(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return [w[:4] for w in words if w not in STOPWORDS and len(w) > 1]


def grounding(memory: str, source: str) -> float:
    """Share of the memory's content words that appear in what the user wrote.

    Compares 4-letter stems so that "hopes"/"hoping" or "studies"/"studying"
    still match. A memory with low grounding was invented, not extracted.
    """
    mem = [w for w in _stems(memory)]
    if not mem:
        return 0.0
    src = set(_stems(source))
    # Short stems (e.g. numbers, initialisms) must match exactly-ish too.
    hits = sum(1 for w in mem if w in src)
    return hits / len(mem)


GROUNDING_THRESHOLD = 0.6
