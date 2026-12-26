"""AI spending. The most a call could cost is reserved before it is made."""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass

from core.contracts import MigrationError, ModelProvider, ModelRequest, ModelResult, Usage


class SpendLimitReached(MigrationError):
    pass


@dataclass(frozen=True)
class Call:
    step: str
    model: str
    usage: Usage
    cost_usd: float
    seconds: float
    problem: str


class Ledger:
    def __init__(self, provider: ModelProvider, limit_usd: float):
        self.provider, self.limit, self.calls = provider, limit_usd, []

    @property
    def spent(self) -> float:
        return sum(c.cost_usd for c in self.calls)

    def worst_case(self, r: ModelRequest) -> float:
        # Code averages 3 to 4 characters per token; 2 leaves room for the schema and odd text.
        tokens = (len(r.system) + len(r.shared) + len(r.prompt) + len(str(r.schema))) // 2 + 1000
        price = self.provider.price
        return (tokens * max(price.input, price.cache_write) + r.max_tokens * price.output) / 1_000_000

    def ask(self, request: ModelRequest) -> ModelResult:
        if self.spent + self.worst_case(request) > self.limit:
            raise SpendLimitReached(
                f"Stopped before '{request.step}': ${self.spent:.2f} is spent and the next call could pass "
                f"the ${self.limit:.2f} limit."
            )
        started = time.monotonic()
        result = self.provider.generate(request)
        self.calls.append(
            Call(
                request.step,
                self.provider.model,
                result.usage,
                result.usage.cost(self.provider.price),
                round(time.monotonic() - started, 1),
                result.problem,
            )
        )
        return result

    def as_dict(self) -> dict:
        return {
            "limit_usd": self.limit,
            "spent_usd": round(self.spent, 4),
            "calls": [asdict(c) for c in self.calls],
        }
