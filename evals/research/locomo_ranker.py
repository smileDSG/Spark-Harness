"""Development-only BM25 ranking for archived LoCoMo dialogue turns."""

from __future__ import annotations

import math
import re
from collections import Counter


STOPWORDS = frozenset({
    "a", "about", "after", "and", "are", "as", "at", "be", "both", "by",
    "did", "do", "does", "for", "from", "had", "has", "have", "her", "his",
    "how", "in", "is", "it", "of", "on", "own", "she", "the", "their",
    "they", "to", "was", "were", "what", "when", "where", "which", "who",
    "why", "with", "would",
})
MONTHS = frozenset({
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december",
})


def tokens(text: str) -> list[str]:
    return [word for word in re.findall(r"[a-z0-9]+", text.lower())
            if word not in STOPWORDS]


def bm25_index(turns: list[dict]) -> tuple[list[Counter], dict[str, float], float]:
    docs = [Counter(tokens(turn["text"])) for turn in turns]
    n = len(docs)
    frequencies = Counter(word for doc in docs for word in doc)
    idf = {
        word: math.log1p((n - count + 0.5) / (count + 0.5))
        for word, count in frequencies.items()
    }
    avg_length = sum(sum(doc.values()) for doc in docs) / max(n, 1)
    return docs, idf, avg_length


def rank(question: str, turns: list[dict], index: tuple, *, variant: str,
         limit: int = 8) -> list[str]:
    if variant not in {"v1", "v2"}:
        raise ValueError(f"unsupported variant: {variant}")
    docs, idf, avg_length = index
    query = set(tokens(question))
    speakers = {turn["speaker"].lower() for turn in turns}
    question_speakers = speakers & query
    question_months = MONTHS & query
    scored = []
    for position, (turn, doc) in enumerate(zip(turns, docs)):
        length = sum(doc.values())
        score = sum(
            idf.get(word, 0.0) * (count * 2.2) /
            (count + 1.2 * (0.25 + 0.75 * length / max(avg_length, 1)))
            for word in query if (count := doc.get(word, 0))
        )
        if variant == "v2" and score:
            if turn["speaker"].lower() in question_speakers:
                score += 0.25
            if any(month in turn["session_date"].lower() for month in question_months):
                score += 0.3
        if score:
            scored.append((score, -position, turn["dia_id"]))
    scored.sort(reverse=True)
    return [evidence_id for _, _, evidence_id in scored[:limit]]
