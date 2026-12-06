"""Name and account normalization for matching. Pure functions, no I/O.

Normalized values are for comparison only: stored names are never changed.
"""
import re
import unicodedata

HONORIFICS = {"mr", "mrs", "ms", "dr"}
SUFFIXES = {"jr", "sr", "ii", "iii"}
# A trailing ", LLC" or ", L.P." is part of an entity name, not "Last, First".
_ENTITY_TOKENS = {"llc", "lp", "llp", "inc", "ltd", "limited", "corp", "co", "plc", "l", "p"}
# Removed from the end of a normalized fund name, repeatedly, longest first.
FUND_TRAILING = (("limited", "partnership"), ("l", "p"), ("fund",), ("lp",), ("llc",), ("ltd",))

# Every character that is not a letter, digit or whitespace becomes a space.
# Apostrophes are treated like any other punctuation: "O'Brien" -> "o brien"
# (straight and curly apostrophes alike), so the rule is the same everywhere.
_PUNCT = re.compile(r"[^\w\s]|_")
_SPACES = re.compile(r"\s+")


def _clean(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").lower().strip()
    s = _PUNCT.sub(" ", s)
    return _SPACES.sub(" ", s).strip()


def _tokens(s: str) -> list[str]:
    return _clean(s).split()


def _swap_last_first(s: str) -> str:
    """'Doe, John' -> 'John Doe'. Only with exactly one comma, and only when the
    part after it is not just suffixes or entity words ('Holdings, LLC')."""
    if s.count(",") != 1:
        return s
    last, first = (part.strip() for part in s.split(","))
    first_tokens = _tokens(first)
    if not last or not first_tokens or all(t in SUFFIXES | _ENTITY_TOKENS for t in first_tokens):
        return s
    # Suffixes written after the first name ('Doe, John Jr.') stay at the end.
    trailing = []
    while first_tokens and first_tokens[-1] in SUFFIXES:
        trailing.insert(0, first_tokens.pop())
    return " ".join(first_tokens + [last] + trailing)


def normalize_name(s: str) -> str:
    """NFKC, lowercase, punctuation to spaces, 'Last, First' to 'First Last',
    honorifics (mr, mrs, ms, dr) removed at the start, suffixes (jr, sr, ii,
    iii) at the end, whitespace collapsed."""
    s = unicodedata.normalize("NFKC", s or "").strip()
    tokens = _tokens(_swap_last_first(s))
    while len(tokens) > 1 and tokens[0] in HONORIFICS:
        tokens.pop(0)
    while len(tokens) > 1 and tokens[-1] in SUFFIXES:
        tokens.pop()
    return " ".join(tokens)


def normalize_fund_name(s: str) -> str:
    """normalize_name's cleaning, then trailing 'fund', 'lp', 'l p', 'llc',
    'ltd' and 'limited partnership' removed.

    Unlike normalize_name, no 'Last, First' swap and no honorific or suffix
    removal: roman numerals are fund vintages ('Fund II' is not 'Fund III')."""
    tokens = _tokens(s)
    changed = True
    while changed:
        changed = False
        for tail in FUND_TRAILING:
            n = len(tail)
            if len(tokens) > n and tuple(tokens[-n:]) == tail:
                del tokens[-n:]
                changed = True
                break
    return " ".join(tokens)


def normalize_account(s: str) -> str:
    """Remove spaces and dashes, uppercase."""
    return re.sub(r"[\s\-]", "", unicodedata.normalize("NFKC", s or "")).upper()
