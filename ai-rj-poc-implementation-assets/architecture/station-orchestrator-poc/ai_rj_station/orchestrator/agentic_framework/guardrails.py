"""Reusable output validation and retry helpers."""
from __future__ import annotations

from typing import Any, Callable, Sequence


class ValidationError(Exception):
    """Raised when generated output fails a safety or format check."""


class OutputGuardrail:
    """Defense-in-depth text validator for LLM or agent outputs."""

    def __init__(
        self,
        max_words: int | None = None,
        banned_words: Sequence[str] | None = None,
        required_substrings: Sequence[str] | None = None,
    ):
        self.max_words = max_words
        self.banned_words = [word.lower() for word in (banned_words or [])]
        self.required_substrings = [item.lower() for item in (required_substrings or [])]

    def validate(self, text: str) -> None:
        if not text or not text.strip():
            raise ValidationError("Output text cannot be empty.")

        words = text.split()
        if self.max_words and len(words) > self.max_words:
            raise ValidationError(
                f"Word count ({len(words)}) exceeds maximum budget ({self.max_words})."
            )

        lowered = text.lower()
        for banned in self.banned_words:
            if banned in lowered:
                raise ValidationError(f"Output contains prohibited term: '{banned}'.")
        for required in self.required_substrings:
            if required not in lowered:
                raise ValidationError(f"Output missing required substring: '{required}'.")


def run_with_retry(
    generate_fn: Callable[..., Any],
    validator: OutputGuardrail,
    max_retries: int = 3,
    fallback_fn: Callable[..., Any] | None = None,
    *args: Any,
    **kwargs: Any,
) -> Any:
    """Run generation until validation passes, then fall back or raise."""
    last_err: Exception | None = None
    for _ in range(max_retries):
        try:
            result = generate_fn(*args, **kwargs)
            validator.validate(getattr(result, "text", str(result)))
            return result
        except ValidationError as exc:
            last_err = exc
            if "feedback" in kwargs:
                kwargs["feedback"] = str(exc)

    if fallback_fn:
        return fallback_fn(*args, **kwargs)
    raise last_err or ValidationError("Generation failed after maximum retries.")
