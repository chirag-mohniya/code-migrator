"""Finds the code a file needs from the rest of the repo, as a ranked list of pieces.

Three ways, so they can be measured against each other:
- map: follow what each piece uses by name, nearest first
- keyword: BM25 over identifier words, with the file's own text as the query
- hybrid: both rankings merged by reciprocal rank fusion
"""

from __future__ import annotations

import math
import re
from collections import Counter

from core.contracts import Piece

RRF_K = 60  # the usual constant; a bigger one flattens the difference between ranks
EXTRA = 3  # keyword finds added after the map's; more cost a lot of text for little (evals/retrieval)
BUDGET_CHARS = 40_000  # related code sent per module, about 11k tokens


def words(text: str) -> list[str]:
    """Identifier-aware words: get_or_404 and getOr404 both give get, or, 404."""
    out = []
    for token in re.findall(r"[A-Za-z0-9]+", text):
        for part in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", token):
            if len(part) > 1:
                out.append(part.lower())
    return out


class Retriever:
    def __init__(self, pieces: list[Piece]):
        self.pieces = {p.id: p for p in pieces}
        self.order = [p.id for p in pieces]
        self._docs = {p.id: Counter(words(f"{p.name} {p.text}")) for p in pieces}
        self._length = {i: sum(c.values()) for i, c in self._docs.items()}
        self._average = sum(self._length.values()) / max(1, len(self._length))
        df: Counter[str] = Counter()
        for c in self._docs.values():
            df.update(c.keys())
        n = len(self._docs)
        self._idf = {w: math.log(1 + (n - f + 0.5) / (f + 0.5)) for w, f in df.items()}

    def own(self, paths: list[str]) -> list[str]:
        return [i for i in self.order if self.pieces[i].path in paths]

    def by_map(self, paths: list[str]) -> list[str]:
        """Breadth first from the files' own pieces, so what they use directly comes before what that uses."""
        mine = set(self.own(paths))
        seen, ranked, frontier = set(mine), [], list(mine)
        while frontier:
            following = []
            for piece_id in frontier:
                for ref in self.pieces[piece_id].refs:
                    if ref not in seen and ref in self.pieces:
                        seen.add(ref)
                        ranked.append(ref)
                        following.append(ref)
            frontier = following
        return ranked

    def by_keyword(self, paths: list[str], k1: float = 1.2, b: float = 0.75) -> list[str]:
        mine = set(self.own(paths))
        query = Counter(w for i in mine for w in words(self.pieces[i].text))
        scores = {}
        for piece_id, doc in self._docs.items():
            if piece_id in mine:
                continue
            norm = k1 * (1 - b + b * self._length[piece_id] / self._average)
            score = sum(
                self._idf.get(w, 0) * doc[w] * (k1 + 1) / (doc[w] + norm) * math.log(1 + q)
                for w, q in query.items()
                if w in doc
            )
            if score > 0:
                scores[piece_id] = score
        return sorted(scores, key=lambda i: (-scores[i], self.order.index(i)))

    def hybrid(self, paths: list[str]) -> list[str]:
        return fuse(self.by_map(paths), self.by_keyword(paths))

    def context(self, paths: list[str], extra: int = EXTRA, budget_chars: int = BUDGET_CHARS) -> list[str]:
        """What migrations send: everything the map reaches, nearest first, then the best few keyword finds
        (code the map can't see, like routers registered in a loop), cut to the budget."""
        ranked = self.by_map(paths)
        ranked += [i for i in self.by_keyword(paths) if i not in ranked][:extra]
        return self.within(ranked, budget_chars)

    def within(self, ranked: list[str], budget_chars: int) -> list[str]:
        """The best-ranked pieces that fit in the budget, in rank order."""
        out, used = [], 0
        for piece_id in ranked:
            size = len(self.pieces[piece_id].text)
            if used + size <= budget_chars:
                out.append(piece_id)
                used += size
        return out


def fuse(*rankings: list[str]) -> list[str]:
    score: dict[str, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking):
            score[item] = score.get(item, 0) + 1 / (RRF_K + rank + 1)
    first = {item: n for n, item in enumerate(i for r in rankings for i in r)}
    return sorted(score, key=lambda i: (-score[i], first[i]))
