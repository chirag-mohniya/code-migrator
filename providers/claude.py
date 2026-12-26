"""Claude, through Anthropic's official SDK."""

from __future__ import annotations

import json
import time

import anthropic

from core.contracts import MigrationError, ModelRequest, ModelResult, Price, Usage

PRICES = {  # USD per million tokens; the default 5-minute cache costs 1.25x the input price to write
    "claude-opus-5-6": Price(input=4, output=20, cache_read=0.20, cache_write=5),
    "claude-sonnet-5-6": Price(input=2, output=10, cache_read=0.10, cache_write=2.5),
}
CONNECTION_TRIES, CONNECTION_WAIT = 3, 10  # tries, and seconds to wait after the first failure
PROBLEMS = {
    "max_tokens": "it was cut off because it was too long",
    "refusal": "the model declined to answer",
    "schema_enforcement_failed": "it did not have the required shape",
}


class Claude:
    name = "Anthropic"

    def __init__(
        self,
        model: str = "claude-opus-5-6",
        effort: str = "medium",
        client: anthropic.Anthropic | None = None,
    ):
        if model not in PRICES:
            raise MigrationError(
                f"No price is known for {model}, so the spending limit could not be enforced."
            )
        self.model, self.effort, self.price = model, effort, PRICES[model]
        self.client = client or anthropic.Anthropic()

    def generate(self, request: ModelRequest) -> ModelResult:
        content = [{"type": "text", "text": request.prompt}]
        if request.shared:
            content.insert(
                0, {"type": "text", "text": request.shared, "cache_control": {"type": "ephemeral"}}
            )
        for attempt in range(CONNECTION_TRIES):
            try:
                # streamed, because long answers would otherwise time out
                with self.client.messages.stream(
                    model=self.model,
                    max_tokens=request.max_tokens,
                    system=[{"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}],
                    messages=[{"role": "user", "content": content}],
                    output_config={
                        "effort": self.effort,
                        "format": {"type": "json_schema", "schema": request.schema},
                    },
                ) as stream:
                    message = stream.get_final_message()
                break
            except (
                anthropic.APIConnectionError
            ) as e:  # a dropped connection, even mid-answer, is worth another go
                if attempt == CONNECTION_TRIES - 1:
                    raise self._explain(e) from None
                time.sleep(CONNECTION_WAIT * (attempt + 1))
            except (TypeError, anthropic.AnthropicError) as e:
                raise self._explain(e) from None
        u = message.usage
        usage = Usage(
            u.input_tokens,
            u.output_tokens,
            u.cache_read_input_tokens or 0,
            u.cache_creation_input_tokens or 0,
        )
        if message.stop_reason != "end_turn":
            return ModelResult(
                None,
                PROBLEMS.get(message.stop_reason or "", f"it stopped early ({message.stop_reason})"),
                usage,
            )
        text = next((b.text for b in reversed(message.content) if b.type == "text"), "")
        try:
            return ModelResult(json.loads(text), "", usage)
        except ValueError:
            return ModelResult(None, "it was not valid JSON", usage)

    def verify(self) -> None:
        """Check the key, the model and the credit before any code is sent. The test request is one token."""
        try:
            self.client.models.retrieve(self.model)
            self.client.messages.create(
                model=self.model, max_tokens=1, messages=[{"role": "user", "content": "hi"}]
            )
        except (TypeError, anthropic.AnthropicError) as e:
            raise self._explain(e) from None

    def _explain(self, e: Exception) -> MigrationError:
        if isinstance(e, anthropic.AuthenticationError):
            return MigrationError("Anthropic did not accept the API key or sign-in.")
        if isinstance(e, anthropic.NotFoundError | anthropic.PermissionDeniedError):
            return MigrationError(f"This Anthropic account can't use {self.model}.")
        if isinstance(e, anthropic.APIConnectionError):
            return MigrationError("Anthropic could not be reached. Check the internet connection.")
        if isinstance(e, anthropic.APIStatusError) and "credit balance" in str(e.message).lower():
            return MigrationError(
                "The Anthropic account has no credit left. Add credit in the Claude Console, then try again."
            )
        if isinstance(e, anthropic.APIStatusError):
            return MigrationError(f"Anthropic returned an error ({e.status_code}): {e.message}")
        return MigrationError(
            "No Anthropic sign-in or API key was found on this computer. See the README, section 'Add your AI key'."
        )
