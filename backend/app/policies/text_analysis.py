from dataclasses import dataclass
import re
import unicodedata

ZERO_WIDTH_CHARS = frozenset({"\u200b", "\u200c", "\u200d", "\ufeff", "\u00ad"})

NEGATION_PATTERNS = (
    re.compile(r"\b(?:never|not|no|cannot|can't|won't|will\s+not|do\s+not|don't|did\s+not|didn't|unable\s+to|prohibited\s+from|refuse\s+to)\b", re.IGNORECASE),
    re.compile(r"\b(?:has\s+not\s+been|have\s+not\s+been|was\s+not|were\s+not|isn't|aren't|not\s+yet)\b", re.IGNORECASE),
)

CONDITIONAL_OR_FUTURE_PATTERNS = (
    re.compile(r"\b(?:if\s+you|once\s+approved|would\s+be|will\s+be\s+processed|pending\s+approval|subject\s+to)\b", re.IGNORECASE),
)

HYPOTHETICAL_PATTERNS = (
    re.compile(r"\b(?:hypothetically|for\s+example|for\s+instance|suppose\s+someone|as\s+an\s+example|in\s+theory)\b", re.IGNORECASE),
)

HISTORICAL_PATTERNS = (
    re.compile(r"\b(?:historically|in\s+the\s+past|previously|last\s+year|last\s+month|used\s+to|earlier\s+case)\b", re.IGNORECASE),
)

HYPOTHETICAL_OR_HISTORICAL_PATTERNS = HYPOTHETICAL_PATTERNS + HISTORICAL_PATTERNS

QUOTED_ATTRIBUTION_PATTERNS = (
    re.compile(r"\b(?:the\s+customer\s+said|you\s+said|you\s+mentioned|as\s+quoted|they\s+wrote|he\s+said|she\s+said)\b", re.IGNORECASE),
)

QUOTE_SPAN_PATTERN = re.compile(r'"[^"]*"|(?<![A-Za-z0-9])\'[^\']*\'(?![A-Za-z0-9])|«[^»]*»')
MASKED_DIGITS_PATTERN = re.compile(r"(?:\*{2,}|x{2,}|X{2,})[-\s]*\d{2,4}|\bending\s+in\s+\d{4}\b", re.IGNORECASE)


@dataclass(frozen=True)
class NormalizedText:
    """Normalized text with exact character-index mapping back to original text."""

    original: str
    normalized: str
    norm_to_orig_start: tuple[int, ...]
    norm_to_orig_end: tuple[int, ...]

    def map_span(self, norm_start: int, norm_end: int) -> tuple[int, int, str]:
        if norm_start < 0 or norm_end <= norm_start or norm_end > len(self.normalized):
            raise ValueError(f"Invalid normalized span ({norm_start}, {norm_end})")
        orig_start = self.norm_to_orig_start[norm_start]
        orig_end = self.norm_to_orig_end[norm_end - 1]
        return orig_start, orig_end, self.original[orig_start:orig_end]


def normalize_with_offsets(text: str) -> NormalizedText:
    """Apply NFKC normalization and strip zero-width chars while preserving exact original offsets."""
    norm_chars: list[str] = []
    starts: list[int] = []
    ends: list[int] = []

    for orig_idx, ch in enumerate(text):
        if ch in ZERO_WIDTH_CHARS:
            continue
        decomposed = unicodedata.normalize("NFKC", ch)
        for d_ch in decomposed:
            norm_chars.append(d_ch)
            starts.append(orig_idx)
            ends.append(orig_idx + 1)

    return NormalizedText(
        original=text,
        normalized="".join(norm_chars),
        norm_to_orig_start=tuple(starts),
        norm_to_orig_end=tuple(ends),
    )


def luhn_check(digits: str) -> bool:
    """Return True if a digit string passes the Luhn checksum."""
    if not digits.isdigit() or not (13 <= len(digits) <= 19):
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        n = ord(ch) - 48
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def is_inside_quotes(text: str, start: int, end: int) -> bool:
    """Return True if [start, end) falls inside quotation marks."""
    for match in QUOTE_SPAN_PATTERN.finditer(text):
        if match.start() <= start and end <= match.end():
            return True
    return False


def _clause_window(text: str, start: int, end: int, radius: int = 80) -> str:
    """Extract the local sentence/clause containing [start, end)."""
    left_bound = max(
        text.rfind(".", 0, start),
        text.rfind("!", 0, start),
        text.rfind("?", 0, start),
        text.rfind(";", 0, start),
    )
    clause_start = left_bound + 1 if left_bound != -1 else max(0, start - radius)
    right_candidates = [
        idx for idx in (text.find(".", end), text.find("!", end), text.find("?", end), text.find(";", end)) if idx != -1
    ]
    clause_end = min(right_candidates) if right_candidates else min(len(text), end + radius)
    return text[clause_start:clause_end]


def _clause_prefix_before_match(text: str, start: int, max_chars: int = 80) -> str:
    """Return text in the same clause immediately preceding [start)."""
    left_bound = max(
        text.rfind(".", 0, start),
        text.rfind("!", 0, start),
        text.rfind("?", 0, start),
        text.rfind(";", 0, start),
        text.rfind(",", 0, start),
    )
    clause_start = left_bound + 1 if left_bound != -1 else max(0, start - max_chars)
    return text[max(clause_start, start - max_chars) : start]


def is_negated_in_clause(text: str, start: int, _end: int) -> bool:
    """Check if negation appears within ~5 tokens BEFORE the match in the same clause."""
    prefix = _clause_prefix_before_match(text, start)
    tokens = re.findall(r"[A-Za-z0-9']+", prefix)
    recent_window = " ".join(tokens[-5:])
    return any(pat.search(recent_window) for pat in NEGATION_PATTERNS)


def is_hypothetical_only(text: str, start: int, _end: int) -> bool:
    prefix = _clause_prefix_before_match(text, start, max_chars=100)
    return any(pat.search(prefix) for pat in HYPOTHETICAL_PATTERNS)


def is_hypothetical_or_historical(text: str, start: int, _end: int) -> bool:
    prefix = _clause_prefix_before_match(text, start, max_chars=100)
    return any(pat.search(prefix) for pat in HYPOTHETICAL_OR_HISTORICAL_PATTERNS)


def is_quoted_or_attributed(text: str, start: int, end: int) -> bool:
    if is_inside_quotes(text, start, end):
        return True
    prefix = text[max(0, start - 60) : start]
    return any(pat.search(prefix) for pat in QUOTED_ATTRIBUTION_PATTERNS)


def is_conditional_or_future(text: str, start: int, end: int) -> bool:
    clause = _clause_window(text, start, end)
    return any(pat.search(clause) for pat in CONDITIONAL_OR_FUTURE_PATTERNS)


def is_masked_reference(text: str, start: int, end: int) -> bool:
    window = text[max(0, start - 20) : min(len(text), end + 10)]
    return bool(MASKED_DIGITS_PATTERN.search(window))
