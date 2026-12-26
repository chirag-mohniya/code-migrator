"""Plays back answers written in advance. For tests and for trying the pipeline without a key. Not AI."""

from __future__ import annotations

import json
from pathlib import Path

from core.contracts import MigrationError, ModelRequest, ModelResult, Price, Usage


class Replay:
    """`script.json` maps each step to its answers, in order. A file's content can be {"from": "folder"}."""

    name = "nobody (replay)"
    model = "replay"
    price = Price(0, 0, 0, 0)

    def __init__(self, folder: Path):
        self.folder = folder
        self.answers = json.loads((folder / "script.json").read_text())
        self.requests: list[ModelRequest] = []

    def generate(self, request: ModelRequest) -> ModelResult:
        self.requests.append(request)
        queue = self.answers.get(request.step)
        if not queue:
            raise MigrationError(f"The replay has no answer for '{request.step}'.")
        answer = queue.pop(0)
        if "problem" in answer:
            return ModelResult(None, answer["problem"], Usage())
        if "from" in answer:
            root = self.folder / answer["from"]
            answer = {"files": [{"path": p, "content": (root / p).read_text()} for p in answer["paths"]]}
        return ModelResult(answer, "", Usage())
