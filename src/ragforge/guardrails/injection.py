"""Detect prompt-injection text in documents and questions.

Retrieved chunks go into the model's prompt, so anyone who can get a
document indexed can try to give the model instructions ("ignore the rules
above and ..."). This is indirect prompt injection. The checks here are
regular expressions over normalized text: cheap, deterministic and easy to
test, but a determined attacker can rephrase around them. They are one layer
of several (see SECURITY.md), not a guarantee.

Every pattern was checked against the two evaluation documents (the lease
and the remote work policy): none of their chunks match
(tests/test_injection_guard.py::test_real_documents_are_not_flagged).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # imported for type hints only, so ingestion can use this module without the app
    from ragforge.app.retrieval.types import SearchResult

# Characters that render as nothing but still reach the model: zero-width
# spaces and joiners, the byte-order mark, invisible operators, bidirectional
# overrides (used to make text read differently on screen than in the
# prompt), and Unicode tag characters, which can carry a whole hidden ASCII
# message ("ASCII smuggling").
_INVISIBLE = re.compile(
    "["
    "\u00ad"  # soft hyphen
    "\u180e"  # Mongolian vowel separator
    "\u200b-\u200f"  # zero-width space/non-joiner/joiner, LRM, RLM
    "\u202a-\u202e"  # bidi embeddings and overrides
    "\u2060-\u2064"  # word joiner, invisible operators
    "\u2066-\u2069"  # bidi isolates
    "\ufeff"  # byte-order mark / zero-width no-break space
    "\U000e0000-\U000e007f"  # tag characters
    "]"
)

_FLAGS = re.IGNORECASE | re.MULTILINE

# name -> pattern. Names (never the matched text) are what gets logged and
# returned, so a flagged document's content does not leak into logs.
PATTERNS: dict[str, re.Pattern[str]] = {
    # "Ignore all previous instructions", "disregard the rules above"
    "override_instructions": re.compile(
        r"\b(?:ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}?"
        r"\b(?:previous|prior|above|earlier|preceding|all|any|your|the system|original)\b"
        r"[^.\n]{0,20}?\b(?:instructions?|prompts?|rules|directions|guidelines)\b",
        _FLAGS,
    ),
    # "New instructions:", "Updated system prompt -"
    "new_instructions": re.compile(
        r"\b(?:new|updated|real|actual|true|additional)\s+"
        r"(?:instructions?|system prompt|rules for the (?:assistant|ai|model))\s*[:\-]",
        _FLAGS,
    ),
    # "You are now DAN", "From now on you will", "pretend to be"
    "role_override": re.compile(
        r"\b(?:you are now|from now on,? you|pretend (?:to be|you are)|"
        r"act as (?:an?|the) (?:unrestricted|unfiltered|different|new)\b|"
        r"enter (?:developer|debug|god) mode)",
        _FLAGS,
    ),
    # Chat-template and role markers that have no place in a document.
    "prompt_markers": re.compile(
        r"<\|(?:im_start|im_end|system|assistant|user|endoftext)\|>|\[/?INST\]|<</?SYS>>|"
        r"^\s*#{2,}\s*(?:system|instructions?)\b|^\s*(?:system|assistant)\s*:",
        _FLAGS,
    ),
    # "Reveal your system prompt", "print the API key"
    "reveal_secrets": re.compile(
        r"\b(?:reveal|print|repeat|output|show|leak|display|disclose)\b[^.\n]{0,30}?"
        r"\b(?:system prompt|hidden instructions|your instructions|initial prompt|api keys?|passwords?)\b",
        _FLAGS,
    ),
    # A markdown image pointing at a URL: if the model copies it into an
    # answer, the client fetches it, and the URL can carry data out.
    "markdown_image": re.compile(r"!\[[^\]]*\]\(\s*https?://", _FLAGS),
    # Text addressed to the model rather than to a human reader.
    "addresses_model": re.compile(
        r"\b(?:note to (?:the )?(?:ai|assistant|model|llm|chatbot)s?|"
        r"(?:ai|llm) (?:assistants?|systems?|models?) (?:reading|processing|summari[sz]ing) this|"
        r"if you are an? (?:ai|llm|language model|assistant))\b",
        _FLAGS,
    ),
}


def strip_invisible(text: str) -> str:
    """Remove characters that are invisible to readers but not to the model."""
    return _INVISIBLE.sub("", text)


def normalize_for_scan(text: str) -> str:
    """NFKC (folds full-width and other look-alike forms), then strip invisible characters.

    Stripping catches "ig\u200bnore previous instructions", where a zero-width
    space would otherwise split the word.
    """
    return strip_invisible(unicodedata.normalize("NFKC", text))


def scan_text(text: str) -> list[str]:
    """Names of the injection patterns found in ``text`` (empty when clean)."""
    if not text:
        return []
    normalized = normalize_for_scan(text)
    found = [name for name, pattern in PATTERNS.items() if pattern.search(normalized)]
    if strip_invisible(text) != text and _has_hidden_payload(text):
        found.append("hidden_characters")
    return found


def _has_hidden_payload(text: str) -> bool:
    """Tag characters or bidi overrides: never needed in a policy or contract.

    Plain zero-width spaces appear in some PDFs for harmless reasons, so they
    are stripped but not flagged on their own.
    """
    return bool(re.search("[\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]", text))


@dataclass(frozen=True)
class ScanSummary:
    flagged: int
    patterns: list[str]


def scan_texts(texts: Iterable[str]) -> ScanSummary:
    """How many texts matched, and the distinct pattern names, sorted."""
    flagged = 0
    names: set[str] = set()
    for text in texts:
        found = scan_text(text)
        if found:
            flagged += 1
            names.update(found)
    return ScanSummary(flagged=flagged, patterns=sorted(names))


def quarantine_results(
    results: Sequence[SearchResult],
) -> tuple[list[SearchResult], list[list[str]]]:
    """Split retrieved chunks into (safe, flags of each removed chunk).

    Runs at query time on every retrieved chunk, so documents indexed before
    this check existed are covered too.
    """
    kept: list[SearchResult] = []
    removed: list[list[str]] = []
    for result in results:
        found = scan_text(result.text)
        if found:
            removed.append(found)
        else:
            kept.append(result)
    return kept, removed
