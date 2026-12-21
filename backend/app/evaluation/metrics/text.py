"""Text normalization and lexical similarity primitives shared by evaluators."""

from __future__ import annotations

import math
import re
import string
from collections import Counter

STOPWORDS = frozenset(
    """a an the is are was were be been being of to in on at for from by with and or but if then than so as
    that this these those it its into over under about what which who whom whose when where why how do does did
    can could should would will shall may might must i you he she we they me him her us them my your our their
    not no yes there here also just very more most some any all each such only own same too s t""".split()
)

_ARTICLES = re.compile(r"\b(a|an|the)\b")
_WS = re.compile(r"\s+")
_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])|\n+")


def normalize(text: str) -> str:
    """SQuAD-style normalization: lowercase, strip punctuation and articles, collapse whitespace."""
    text = text.lower()
    text = text.translate(str.maketrans("", "", string.punctuation))
    text = _ARTICLES.sub(" ", text)
    return _WS.sub(" ", text).strip()


def tokens(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def content_terms(text: str) -> list[str]:
    return [t for t in tokens(text) if t not in STOPWORDS and len(t) > 1]


def stem(word: str) -> str:
    """Very light suffix stripping so 'models'/'model' and 'retrieved'/'retrieve' match."""
    for suffix in ("ing", "edly", "ed", "ies", "es", "s", "ly"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[: -len(suffix)] + ("y" if suffix == "ies" else "")
    return word


def stemmed_terms(text: str) -> list[str]:
    return [stem(t) for t in content_terms(text)]


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT.split(text.strip()) if len(s.strip()) > 2]


def _cosine(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(a[k] * b[k] for k in a.keys() & b.keys())
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def _sublinear(counter: Counter[str]) -> Counter[str]:
    return Counter({k: 1 + math.log(v) for k, v in counter.items()})


def word_cosine(a: str, b: str) -> float:
    return _cosine(_sublinear(Counter(stemmed_terms(a))), _sublinear(Counter(stemmed_terms(b))))


def char_ngram_cosine(a: str, b: str, n: int = 3) -> float:
    def grams(s: str) -> Counter[str]:
        s = f" {normalize(s)} "
        return Counter(s[i : i + n] for i in range(max(0, len(s) - n + 1)))

    return _cosine(grams(a), grams(b))


def lexical_similarity(a: str, b: str) -> float:
    """Offline semantic-similarity approximation: mean of stemmed word cosine and char-trigram cosine."""
    if not a.strip() or not b.strip():
        return 0.0
    return round(0.5 * word_cosine(a, b) + 0.5 * char_ngram_cosine(a, b), 6)


def token_f1(prediction: str, reference: str) -> tuple[float, float, float]:
    """Return (precision, recall, f1) over normalized tokens (SQuAD definition)."""
    pred = normalize(prediction).split()
    ref = normalize(reference).split()
    if not pred and not ref:
        return 1.0, 1.0, 1.0
    if not pred or not ref:
        return 0.0, 0.0, 0.0
    common = Counter(pred) & Counter(ref)
    same = sum(common.values())
    if same == 0:
        return 0.0, 0.0, 0.0
    p = same / len(pred)
    r = same / len(ref)
    return p, r, 2 * p * r / (p + r)


def coverage(required: set[str], text: str) -> float:
    """Fraction of `required` stemmed terms present in `text`."""
    if not required:
        return 1.0
    present = set(stemmed_terms(text))
    return len(required & present) / len(required)
